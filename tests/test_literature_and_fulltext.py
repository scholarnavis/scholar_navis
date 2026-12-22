"""Consolidated literature & fulltext tests: parallel retrieval, batcher, queue, transparent fulltext, and trimmer."""


from __future__ import annotations


# ============================================================================
# Merged from test_literature_parallel_and_queue.py
# ============================================================================

import json
import os
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tests._helpers import ensure_qapp


class TestParallelLiteratureRetrieval(unittest.TestCase):
    """Verify OAFetcher and literature full-text helpers run independent IO in parallel."""

    def test_oa_fetcher_runs_stage1_sources_concurrently(self):
        from src.core.oa import OAFetcher

        fetcher = OAFetcher()
        active_lock = threading.Lock()
        active = 0
        max_active = 0

        def fake_request(url, headers=None, timeout=15):
            nonlocal active, max_active
            with active_lock:
                active += 1
                max_active = max(max_active, active)
            try:
                time.sleep(0.06)
                if "api.openalex.org" in url:
                    return SimpleNamespace(
                        status_code=200,
                        text="{}",
                        url=url,
                        json=lambda: {
                            "open_access": {"is_oa": True, "oa_url": "https://example.org/landing"},
                            "best_oa_location": {"pdf_url": "https://example.org/oa.pdf"},
                            "locations": [],
                        },
                    )
                if "api.unpaywall.org" in url:
                    return SimpleNamespace(
                        status_code=200,
                        text="{}",
                        url=url,
                        json=lambda: {
                            "is_oa": True,
                            "best_oa_location": {"url_for_pdf": "https://repo.org/paper.pdf"},
                            "oa_locations": [],
                        },
                    )
                return SimpleNamespace(status_code=404, text="", url=url, json=lambda: {})
            finally:
                with active_lock:
                    active -= 1

        res = fetcher.fetch_best_oa_pdf("10.1234/test-oa", user_email="u@example.org", request_func=fake_request)
        self.assertTrue(res["is_oa"])
        self.assertGreaterEqual(max_active, 2, "OpenAlex and Unpaywall should run concurrently")
        self.assertEqual(res["pdf_urls"][0], "https://example.org/oa.pdf")
        self.assertIn("https://repo.org/paper.pdf", res["pdf_urls"])

    def test_oa_fetcher_runs_stage2_pmc_and_s2_concurrently(self):
        from src.core.oa import OAFetcher

        fetcher = OAFetcher()
        barrier = threading.Barrier(2, timeout=2.0)

        def fake_pmc(encoded, user_email, ncbi_api_key, request_func):
            barrier.wait()
            return [("https://pmc.example.org/pmc123.pdf", "PubMed_OA")]

        def fake_s2(clean_doi, request_func, checked, failures, io_lock=None):
            barrier.wait()
            return [("https://s2.example.org/semantic_paper.pdf", "Semantic Scholar")]

        with (
            patch.object(fetcher, "_openalex_candidates", return_value=([], False, "")),
            patch.object(fetcher, "_unpaywall_candidates", return_value=([], False, "")),
            patch.object(fetcher, "_pmc_candidates", side_effect=fake_pmc),
            patch.object(fetcher, "_s2_candidates", side_effect=fake_s2),
        ):
            res = fetcher.fetch_best_oa_pdf("10.1234/stage2", user_email="u@example.org", request_func=lambda *a, **k: None)

        self.assertTrue(res["is_oa"])
        self.assertEqual(res["pdf_urls"], [
            "https://pmc.example.org/pmc123.pdf",
            "https://s2.example.org/semantic_paper.pdf",
        ])

    def test_attach_fulltext_fetches_epmc_xml_and_oa_in_parallel_preserving_priority(self):
        from src.core.academic import literature as lit

        records = [
            {"title": "Paper A", "doi": "10.1/a", "citation_count": 500, "type": "article"},
            {"title": "Paper B", "doi": "10.1/b", "citation_count": 300, "type": "article"},
            {"title": "Paper C", "doi": "10.1/c", "citation_count": 100, "type": "article"},
            {"title": "Paper D", "doi": "10.1/d", "citation_count": 50, "type": "article"},
        ]

        xml_active = 0
        xml_max = 0
        oa_active = 0
        oa_max = 0
        lock = threading.Lock()

        def fake_xml(pmcid):
            nonlocal xml_active, xml_max
            with lock:
                xml_active += 1
                xml_max = max(xml_max, xml_active)
            try:
                time.sleep(0.05)
                return f"Body text for {pmcid}. " + ("word " * 140)
            finally:
                with lock:
                    xml_active -= 1

        def fake_oa(doi):
            nonlocal oa_active, oa_max
            with lock:
                oa_active += 1
                oa_max = max(oa_max, oa_active)
            try:
                time.sleep(0.05)
                if doi == "10.1/c":
                    return "", ""
                return f"OA full text for {doi}. " + ("sentence " * 140), "Open access PDF"
            finally:
                with lock:
                    oa_active -= 1

        with (
            patch.object(lit, "europe_pmc_pmcids", return_value={"10.1/a": "PMC1", "10.1/b": "PMC2"}),
            patch.object(lit, "_europe_pmc_xml_text", side_effect=fake_xml),
            patch.object(lit, "_fetch_one_oa_record", side_effect=fake_oa),
        ):
            filled = lit._attach_fulltext(records, limit=3, chars=5000, scan=4)

        self.assertEqual(filled, 3)
        self.assertGreaterEqual(xml_max, 2)
        self.assertGreaterEqual(oa_max, 2)
        self.assertIn("PMC1", records[0]["full_text"])
        self.assertIn("PMC2", records[1]["full_text"])
        self.assertNotIn("full_text", records[2])
        self.assertIn("10.1/d", records[3]["full_text"])

    def test_preprint_pdf_url_checks_biorxiv_and_medrxiv_in_parallel(self):
        from src.core.academic import literature as lit

        barrier = threading.Barrier(2, timeout=2.0)

        def fake_mcp_req(method, url, timeout=15):
            barrier.wait()
            if "/medrxiv/" in url:
                return SimpleNamespace(status_code=200, json=lambda: {"collection": [{"version": "2"}, {"version": "3"}]})
            return SimpleNamespace(status_code=404, json=lambda: {})

        with patch.object(lit, "mcp_request", side_effect=fake_mcp_req):
            url, label = lit._preprint_pdf_url("10.1101/2025.01.01.123456")

        self.assertEqual(url, "https://www.medrxiv.org/content/10.1101/2025.01.01.123456v3.full.pdf")
        self.assertEqual(label, "medrxiv preprint v3")


class TestContextAwareLiteratureBatcher(unittest.TestCase):
    """Verify subagent batch packing, parallel review, citation grounding, and fallbacks."""

    def test_batch_limits_and_token_packing_adapt_to_context_window(self):
        from src.core.agent.literature_batcher import derive_batch_limits, pack_batches

        small = derive_batch_limits(8_000)
        large = derive_batch_limits(128_000)
        self.assertEqual(small["nominal_batch_size"], 3)
        self.assertEqual(large["nominal_batch_size"], 5)
        self.assertLess(small["subagent_input_tokens"], large["subagent_input_tokens"])

        # 12 short abstracts pack into 5+5+2 on large context
        short_records = [
            {
                "_mcp_cite_id": i + 1,
                "citation_token": f'<a href="ref://cite?n={i + 1}">[{i + 1}]</a>',
                "title": f"Paper {i + 1}",
                "doi": f"10.1000/p{i + 1}",
                "abstract": "Arabidopsis blue-light receptor phototropin signaling increases stomatal conductance.",
            }
            for i in range(12)
        ]
        batches_large = pack_batches(short_records, 128_000)
        self.assertEqual([len(b) for b in batches_large], [5, 5, 2])

        # Heavy full-text records on small 8k context must split cleanly under token cap
        heavy_records = [
            {
                "_mcp_cite_id": i + 1,
                "citation_token": f'<a href="ref://cite?n={i + 1}">[{i + 1}]</a>',
                "title": f"Heavy Paper {i + 1}",
                "doi": f"10.1000/h{i + 1}",
                "abstract": "Short abstract.",
                "full_text": "Detailed experimental section. " * 900,
            }
            for i in range(4)
        ]
        batches_small = pack_batches(heavy_records, 8_000)
        self.assertGreaterEqual(len(batches_small), 2)
        for batch in batches_small:
            for _idx, _raw, prep in batch:
                self.assertLessEqual(len(json.dumps(prep, ensure_ascii=False)),
                                     small["single_article_char_cap"] + 200)

    def test_parallel_batch_review_preserves_authoritative_dois_quotes_and_fallbacks(self):
        from src.core.agent.runtime import AgentRuntime

        records = [
            {
                "title": f"Study {i + 1} on PHOT1 phosphorylation",
                "authors": ["Alice Smith", "Bob Jones"],
                "year": 2024,
                "journal": "Plant Cell",
                "citation_count": 20 + i,
                "doi": f"10.1093/pc/00{i + 1}",
                "url": f"https://doi.org/10.1093/pc/00{i + 1}",
                "abstract": (
                    f"Exact study {i + 1} abstract sentence demonstrating PHOT1 autophosphorylation "
                    f"at Ser851 triggers NPH3 dephosphorylation under blue light conditions."
                ),
            }
            for i in range(10)
        ]

        active_lock = threading.Lock()
        active_calls = 0
        max_calls = 0

        class FakeBatchLLM:
            model_name = "gpt-4o"
            base_url = "https://api.openai.com/v1"

            def chat(self, messages, **kwargs):
                nonlocal active_calls, max_calls
                with active_lock:
                    active_calls += 1
                    max_calls = max(max_calls, active_calls)
                try:
                    time.sleep(0.04)
                    user_text = messages[-1]["content"]
                    if "Batch 2 of" in user_text:
                        raise RuntimeError("transient batch failure")
                    json_part = user_text.split("\n\n", 1)[1]
                    batch_items = json.loads(json_part)
                    first = batch_items[0]
                    # Intentionally test that authoritative DOI is restored even if subagent omitted it
                    out = {
                        "relevant": [
                            {
                                "cite_id": first["cite_id"],
                                "relevance": "high",
                                "key_findings": "PHOT1 Ser851 regulates NPH3.",
                                "verbatim_quotes": [first["abstract"]],
                                "needs_fulltext": True,
                            }
                        ],
                        "excluded": [
                            {"cite_id": item["cite_id"], "reason": "secondary"}
                            for item in batch_items[1:]
                        ],
                    }
                    return {
                        "content": json.dumps(out, ensure_ascii=False),
                        "_usage": {"prompt_tokens": 120, "completion_tokens": 45},
                    }
                finally:
                    with active_lock:
                        active_calls -= 1

        cited_items = []

        def cite_collector(meta):
            cited_items.append(meta)
            return len(cited_items)

        class FakeSkillMgr:
            bio_skill_names = ()
            academic_skills = {"search_academic_literature"}

            def is_skill_available(self, name):
                return name == "search_academic_literature"

            def call_skill(self, name, args):
                return json.dumps({"status": "success", "results": records}, ensure_ascii=False)

        rt = AgentRuntime(
            main_llm=FakeBatchLLM(),
            skill_manager=FakeSkillMgr(),
            mcp_manager=None,
            cite_collector=cite_collector,
        )
        rt.current_query = "How does PHOT1 activate NPH3?"
        msgs = []
        rt._execute_tool_calls(
            [{
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "search_academic_literature",
                    "arguments": json.dumps({"query": "PHOT1 NPH3"}),
                },
            }],
            msgs,
            emit_token=lambda _t: None,
            is_cancelled=lambda: False,
        )

        self.assertEqual(len(msgs), 1)
        payload = json.loads(msgs[0]["content"])
        self.assertTrue(payload["batch_reviewed"])
        self.assertEqual(payload["total_articles"], 10)
        self.assertEqual(payload["batch_count"], 2)
        self.assertGreaterEqual(max_calls, 2)
        self.assertEqual(rt.last_usage["prompt_tokens"], 120)
        self.assertEqual(rt.last_usage["completion_tokens"], 45)

        # Batch 1 relevant paper keeps authoritative DOI & citation_token + fulltext flag;
        # Batch 2 (which raised) degraded deterministically into unscreened records without losing DOIs.
        dois_in_results = {r.get("doi") for r in payload["results"]}
        self.assertIn("10.1093/pc/001", dois_in_results)
        self.assertIn("10.1093/pc/006", dois_in_results)
        self.assertEqual(payload["needs_fulltext_candidates"][0]["doi"], "10.1093/pc/001")
        # Full original abstract survived in evidence_store despite batch digest
        self.assertIsNotNone(rt.evidence_store.verify_snippet(
            "PHOT1 autophosphorylation at Ser851 triggers NPH3 dephosphorylation",
            doi="10.1093/pc/001",
        ))


class TestFulltextBridgeAndRuntimeQueue(unittest.TestCase):
    """Verify multi-request FIFO isolation in fulltext_bridge and deduplication in AgentRuntime."""

    def test_fulltext_bridge_concurrent_request_ids_and_cancel(self):
        from src.core import fulltext_bridge

        cid = "conv-multi-queue"
        fulltext_bridge.cancel_conversation(cid)
        h1 = fulltext_bridge.begin(cid, request_id="req_1")
        h2 = fulltext_bridge.begin(cid, request_id="req_2")
        h3 = fulltext_bridge.begin(cid, request_id="req_3")
        self.assertEqual(fulltext_bridge.pending_count(cid), 3)

        results = {}

        def _waiter(key, handle):
            results[key] = fulltext_bridge.wait(cid, handle, timeout=5.0)

        t1 = threading.Thread(target=_waiter, args=("r1", h1), daemon=True)
        t2 = threading.Thread(target=_waiter, args=("r2", h2), daemon=True)
        t3 = threading.Thread(target=_waiter, args=("r3", h3), daemon=True)
        for t in (t1, t2, t3):
            t.start()

        # Signal req_2 out of order; req_1 and req_3 must stay pending
        self.assertTrue(fulltext_bridge.signal(cid, True, "/tmp/two.pdf", request_id="req_2"))
        t2.join(timeout=2.0)
        self.assertEqual(results["r2"], (True, "/tmp/two.pdf", ""))
        self.assertTrue(fulltext_bridge.pending(cid, "req_1"))
        self.assertTrue(fulltext_bridge.pending(cid, "req_3"))

        # Cancel conversation releases all remaining waiters immediately
        woken = fulltext_bridge.cancel_conversation(cid, "user cancelled")
        self.assertEqual(woken, 2)
        t1.join(timeout=2.0)
        t3.join(timeout=2.0)
        self.assertEqual(results["r1"][0], False)
        self.assertEqual(results["r3"][0], False)
        self.assertFalse(fulltext_bridge.pending(cid))

    def test_runtime_dedupes_same_doi_and_enqueues_distinct_dois_concurrently(self):
        from src.core.agent.runtime import AgentRuntime, reset_fulltext_escalation

        reset_fulltext_escalation()
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
            pdf_path = tf.name

        try:
            prompted = []
            prompt_lock = threading.Lock()
            distinct_barrier = threading.Barrier(2, timeout=2.0)

            def waiter(payload):
                doi = payload.get("doi")
                with prompt_lock:
                    prompted.append(doi)
                if doi in ("10.1/d1", "10.1/d2"):
                    distinct_barrier.wait()
                else:
                    time.sleep(0.05)
                return True, pdf_path, ""

            rt = AgentRuntime(main_llm=None, skill_manager=None, mcp_manager=None)
            rt.fulltext_waiter = waiter
            rt.current_query = "What is the sample size?"

            fake_pages = [(1, "Measured sample size n=42 Arabidopsis seedlings in triplicate experiments.")]
            with (
                patch("src.core.fulltext_store.resolve", return_value=""),
                patch("src.core.fulltext_store.link", return_value=True),
                patch.object(rt, "_load_user_pdf", return_value=(fake_pages, {"doi": "10.1/shared"})),
                patch.object(rt, "_analyse_fulltext", return_value="Sample size is n=42 [p1]."),
            ):
                # Two distinct DOIs must enqueue simultaneously without serial lock deadlock
                res_distinct = {}
                t_a = threading.Thread(
                    target=lambda: res_distinct.setdefault("a", json.loads(rt._handle_request_fulltext({"doi": "10.1/d1"}))),
                    daemon=True,
                )
                t_b = threading.Thread(
                    target=lambda: res_distinct.setdefault("b", json.loads(rt._handle_request_fulltext({"doi": "10.1/d2"}))),
                    daemon=True,
                )
                t_a.start()
                t_b.start()
                t_a.join(timeout=3.0)
                t_b.join(timeout=3.0)
                self.assertEqual(res_distinct["a"]["status"], "success")
                self.assertEqual(res_distinct["b"]["status"], "success")

                # Two concurrent workers requesting the SAME DOI prompt only once and both succeed
                res_same = {}
                t_s1 = threading.Thread(
                    target=lambda: res_same.setdefault("1", json.loads(rt._handle_request_fulltext({"doi": "10.1/shared"}))),
                    daemon=True,
                )
                t_s2 = threading.Thread(
                    target=lambda: res_same.setdefault("2", json.loads(rt._handle_request_fulltext({"doi": "10.1/shared"}))),
                    daemon=True,
                )
                t_s1.start()
                t_s2.start()
                t_s1.join(timeout=3.0)
                t_s2.join(timeout=3.0)
                self.assertEqual(res_same["1"]["status"], "success")
                self.assertEqual(res_same["2"]["status"], "success")
                self.assertEqual(prompted.count("10.1/shared"), 1)
        finally:
            reset_fulltext_escalation()
            try:
                os.remove(pdf_path)
            except OSError:
                pass


class TestFulltextDialogUIQueue(unittest.TestCase):
    """Verify UI FIFO dialog queue advances one popup at a time and Skip Remaining drains."""

    def test_fifo_dialog_queue_and_skip_remaining(self):
        ensure_qapp()
        from PySide6.QtWidgets import QApplication, QWidget

        from src.core import fulltext_bridge
        from src.tools.chat_mixins.response_flow import ChatResponseFlowMixin

        cid = "ui-queue-tab"
        fulltext_bridge.cancel_conversation(cid)

        class DummyConversation(ChatResponseFlowMixin):
            def __init__(self):
                self.widget = QWidget()

            def _tab_id(self):
                return cid

        conv = DummyConversation()
        h1 = fulltext_bridge.begin(cid, request_id="r1")
        h2 = fulltext_bridge.begin(cid, request_id="r2")
        h3 = fulltext_bridge.begin(cid, request_id="r3")

        with patch.object(conv, "_notify_fulltext_request", lambda *a, **k: None):
            conv._open_fulltext_dialog({"title": "Paper 1", "doi": "10.1/1", "request_id": "r1"})
            conv._open_fulltext_dialog({"title": "Paper 2", "doi": "10.1/2", "request_id": "r2"})
            conv._open_fulltext_dialog({"title": "Paper 3", "doi": "10.1/3", "request_id": "r3"})
            QApplication.processEvents()

            # Dialog 1 is active; 2 and 3 remain queued in FIFO order
            d1 = conv._fulltext_dialog
            self.assertIsNotNone(d1)
            self.assertEqual(d1._request_id, "r1")
            self.assertTrue(d1.lbl_queue.isVisible())
            self.assertTrue(d1.btn_skip_all.isVisible())
            self.assertEqual(len(conv._fulltext_queue), 2)

            # Cancelling dialog 1 settles ONLY r1 and pops dialog 2
            d1._on_cancel()
            QApplication.processEvents()
            self.assertEqual(fulltext_bridge.wait(cid, h1, timeout=1.0)[0], False)

            d2 = conv._fulltext_dialog
            self.assertIsNotNone(d2)
            self.assertEqual(d2._request_id, "r2")
            self.assertTrue(d2.btn_skip_all.isVisible())
            self.assertEqual(len(conv._fulltext_queue), 1)

            # Skip Remaining on dialog 2 settles BOTH r2 and queued r3 with no 3rd popup
            d2._on_skip_all()
            QApplication.processEvents()
            self.assertEqual(fulltext_bridge.wait(cid, h2, timeout=1.0)[0], False)
            self.assertEqual(fulltext_bridge.wait(cid, h3, timeout=1.0)[0], False)
            self.assertIsNone(conv._fulltext_dialog)
            self.assertEqual(len(conv._fulltext_queue), 0)

        conv.widget.deleteLater()
        fulltext_bridge.cancel_conversation(cid)


# ============================================================================
# Merged from test_transparent_fulltext_and_trimmer.py
# ============================================================================

import json
import os
import tempfile
import unittest
from unittest import mock

from src.core import fulltext_store, fulltext_trimmer
from src.core.agent.runtime import AgentRuntime, reset_fulltext_escalation
from src.core.agent.tool_pool import ALWAYS_TOOL_KEYS, build_tool_pool
from src.core.skill_manager import SkillManager


def _make_pdf(path: str, pages_text: list[str]) -> str:
    import fitz

    doc = fitz.open()
    for txt in pages_text:
        page = doc.new_page()
        page.insert_textbox(fitz.Rect(50, 50, 550, 780), txt, fontsize=10)
    doc.save(path)
    doc.close()
    return path


class TestFulltextTrimmer(unittest.TestCase):
    def test_trim_standard_imrad_back_matter(self):
        body_intro = (
            "Abstract\n"
            "We investigated phototropism in Arabidopsis thaliana seedlings under blue light. "
            + ("Experimental observations confirm PHOT1 phosphorylation kinetics. " * 25)
            + "\n\nResults\n"
            + ("Mutant lines showed 48.2% reduction in hypocotyl curvature (n=36, p < 0.001). " * 20)
            + "\n\nDiscussion\n"
            + ("Please see References for earlier work on NPH3 and PKS1 signaling cascades. " * 10)
        )
        back_matter = (
            "\n\nAcknowledgements\n"
            "We thank Dr. Smith for technical assistance with confocal microscopy.\n\n"
            "Funding\n"
            "This study was funded by National Science Foundation grant 123456.\n\n"
            "Disclaimer\n"
            "The views expressed in this article are those of the authors alone.\n\n"
            "References\n"
            "1. Briggs WR, Christie JM. Phototropins 1 and 2. Trends Plant Sci. 2002.\n"
            "2. Lariguet P, Fankhauser C. Hypocotyl growth orientation. Plant J. 2004.\n"
            + ("3. Author A et al. Reference entry filler text for bibliography. 2020.\n" * 30)
        )
        res = fulltext_trimmer.trim_fulltext(body_intro + back_matter)
        self.assertIn("48.2% reduction in hypocotyl curvature", res.text)
        self.assertIn("Please see References for earlier work", res.text)
        self.assertNotIn("Briggs WR, Christie JM", res.text)
        self.assertNotIn("National Science Foundation grant", res.text)
        self.assertNotIn("views expressed in this article", res.text)
        self.assertGreater(res.saved_chars, 500)
        self.assertTrue(any("acknowledg" in s.lower() for s in res.removed_sections))

    def test_preserve_nature_style_methods_after_references(self):
        main_body = (
            "Introduction & Results\n"
            + ("Single-cell RNA-seq of cotton ovules revealed 12 distinct epidermal clusters. " * 30)
        )
        refs_block = (
            "\n\nReferences\n"
            + ("1. Doe J et al. Cotton fiber development. Nature. 2019.\n" * 20)
        )
        methods_block = (
            "\n\nMethods\n"
            + ("Plant materials: Gossypium hirsutum TM-1 ovules were collected at 0 DPA (n=18). " * 15)
        )
        trailing_back = (
            "\n\nAuthor Contributions\n"
            "A.B. performed sequencing; C.D. analyzed data.\n\n"
            "Competing Interests\n"
            "The authors declare no competing interests.\n"
        )
        full = main_body + refs_block + methods_block + trailing_back
        res = fulltext_trimmer.trim_fulltext(full)
        self.assertIn("12 distinct epidermal clusters", res.text)
        self.assertIn("Gossypium hirsutum TM-1 ovules were collected at 0 DPA", res.text)
        self.assertNotIn("Doe J et al. Cotton fiber development", res.text)
        self.assertNotIn("declare no competing interests", res.text)

    def test_trim_pages_keeps_page_numbers_and_cuts_transition_page(self):
        p1 = "Introduction\n" + ("Phototropin signaling drives plant bending toward light. " * 25)
        p2 = "Results\n" + ("Curvature angle reached 62.5 degrees after 120 minutes (n=24). " * 25)
        p3 = (
            "Discussion\n"
            "Our measurements align with previous genetic screens of nph3 mutants.\n\n"
            "## References\n"
            "1. Smith et al. 2018. Plant Cell.\n"
            "2. Jones et al. 2020. Nature Plants.\n"
        )
        p4 = "3. More bibliography entries.\n" * 40
        res = fulltext_trimmer.trim_fulltext_pages([(1, p1), (2, p2), (3, p3), (4, p4)])
        page_nums = [pno for pno, _txt in res.pages]
        self.assertEqual(page_nums, [1, 2, 3])
        self.assertIn("previous genetic screens of nph3 mutants", res.pages[2][1])
        self.assertNotIn("Smith et al. 2018", res.pages[2][1])

    def test_strip_jats_xml_back_matter(self):
        xml = (
            "<article><front><article-title>Test Title</article-title></front>"
            "<body><sec><title>Results</title><p>Sample size was n=30.</p></sec></body>"
            "<back><ack><p>Thanks to everyone.</p></ack>"
            "<ref-list><ref><mixed-citation>Ref 1</mixed-citation></ref></ref-list></back></article>"
        )
        cleaned = fulltext_trimmer.strip_jats_xml_back_matter(xml)
        self.assertIn("Sample size was n=30.", cleaned)
        self.assertNotIn("Thanks to everyone.", cleaned)
        self.assertNotIn("Ref 1", cleaned)

    def test_short_document_guardrail_never_overtrims(self):
        short_doc = "Abstract\nShort note.\nReferences\n1. A."
        res = fulltext_trimmer.trim_fulltext(short_doc)
        self.assertEqual(res.text, short_doc)
        self.assertEqual(res.removed_sections, [])


class TestTransparentNonOAFulltextTool(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._links_file = os.path.join(self._tmp.name, "fulltext_links.json")
        reset_fulltext_escalation()
        self.addCleanup(reset_fulltext_escalation)

    def test_request_fulltext_hidden_from_tool_pool(self):
        self.assertNotIn("request_fulltext", ALWAYS_TOOL_KEYS)
        skill_mgr = SkillManager.get_instance()
        pool = build_tool_pool(
            skill_mgr,
            None,
            use_academic=True,
            academic_tags=["Literature"],
            use_external=False,
            external_names=None,
        )
        self.assertTrue(pool.has("fetch_paper_fulltext"))
        self.assertFalse(pool.has("request_fulltext"))

    def test_transparent_cache_hit_corrupt_fallback_and_trimming(self):
        doi = "10.1038/s41477-026-99999-1"
        title = "Transparent Fulltext Retrieval in Plant Biology"

        p1 = (
            f"{title}\nDOI: {doi}\n"
            + ("Introduction: Blue-light perception requires PHOT1 kinase activity in seedlings. " * 22)
        )
        p2 = (
            "Results\n"
            + ("Transgenic lines exhibited 37.4% higher stomatal conductance (n=20, p < 0.002). " * 22)
            + "\n\nAcknowledgements\nWe thank the greenhouse staff.\n"
            + "\nDisclaimer\nAuthors bear sole responsibility.\n"
            + "\nReferences\n"
            + ("1. Doe J et al. Reference line for testing trimming. 2021.\n" * 20)
        )
        good_pdf = _make_pdf(os.path.join(self._tmp.name, "good_paper.pdf"), [p1, p2])
        broken_pdf = os.path.join(self._tmp.name, "broken_paper.pdf")
        with open(broken_pdf, "wb") as f:
            f.write(b"not a valid pdf")

        skill_mgr = SkillManager.get_instance()
        rt = AgentRuntime(main_llm=None, skill_manager=skill_mgr, mcp_manager=None)
        prompt_calls = []

        def fake_waiter(payload):
            prompt_calls.append(dict(payload))
            return True, good_pdf, ""

        rt.fulltext_waiter = fake_waiter

        no_oa_json = json.dumps({
            "status": "success",
            "doi": doi,
            "full_text": "",
            "source": "",
            "conclusion": "no_open_access_copy",
            "sources_checked": ["Europe PMC"],
            "sources_failed": [],
            "message": "No OA copy.",
        })

        with (
            mock.patch.object(fulltext_store, "links_path", return_value=self._links_file),
            mock.patch.object(skill_mgr, "call_skill", return_value=no_oa_json) as mock_oa,
        ):
            # 1. Seed a broken/unreadable link record in fulltext_links.json
            with open(self._links_file, "w", encoding="utf-8") as f:
                json.dump({
                    "version": 1,
                    "links": {
                        doi: {
                            "path": broken_pdf,
                            "doi": doi,
                            "title": title,
                            "size": os.path.getsize(broken_pdf),
                            "mtime": int(os.path.getmtime(broken_pdf)),
                            "sha256": "deadbeef",
                        }
                    },
                }, f)

            # Calling ONLY fetch_paper_fulltext:
            # - tries linked broken_pdf -> fails & unlinks
            # - falls through OA (returns no_open_access_copy)
            # - transparently pops up manual submission waiter -> gets good_pdf
            # - links good_pdf & returns trimmed body (without References/Acknowledgements/Disclaimer)
            raw1 = rt._dispatch_tool("fetch_paper_fulltext", {"doi": doi, "title": title})
            data1 = json.loads(raw1)
            self.assertEqual(data1["status"], "success")
            self.assertEqual(len(prompt_calls), 1)
            self.assertIn("37.4% higher stomatal conductance", data1["full_text"])
            self.assertNotIn("Doe J et al. Reference line", data1["full_text"])
            self.assertNotIn("greenhouse staff", data1["full_text"])
            self.assertNotIn("sole responsibility", data1["full_text"])
            self.assertTrue(data1.get("trimmed_sections"))
            self.assertEqual(fulltext_store.resolve(doi, title), os.path.abspath(good_pdf))

            # EvidenceStore must verify verbatim snippet from the delivered paper
            self.assertIsNotNone(
                rt.evidence_store.verify_snippet(
                    "37.4% higher stomatal conductance (n=20, p < 0.002)",
                    doi=doi,
                    title=title,
                )
            )

            # 2. Second call in a fresh turn: hits local linked record directly!
            #    Neither OA network nor manual popup should be triggered.
            reset_fulltext_escalation()
            mock_oa.reset_mock()
            raw2 = rt._dispatch_tool("fetch_paper_fulltext", {"doi": doi, "title": title})
            data2 = json.loads(raw2)
            self.assertEqual(data2["status"], "success")
            self.assertEqual(data2["source"], "linked local full text")
            self.assertEqual(len(prompt_calls), 1)  # still 1 — no second popup!
            mock_oa.assert_not_called()
            self.assertIn("37.4% higher stomatal conductance", data2["full_text"])
            self.assertNotIn("Doe J et al. Reference line", data2["full_text"])


if __name__ == "__main__":
    unittest.main()
