"""Tests for transparent non-OA full-text retrieval and back-matter trimming."""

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
