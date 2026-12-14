import test from 'node:test';
import assert from 'node:assert/strict';

import {
  buildAccessionsDigest,
  buildDownloadsDigest,
  buildFormDigest,
  buildGuideMessages,
  buildTablesAndSequencesDigest,
  mergeFrameSnapshots,
  parseGuideResponse,
  resolveSelectLabelsInPlan,
  summarizeWebContextForTab,
} from '../shared/form_analyzer.js';

test('mergeFrameSnapshots & buildFormDigest combine main page and iframe forms', () => {
  const merged = mergeFrameSnapshots([
    {
      frameId: 0,
      isTopFrame: true,
      url: 'https://db.org/tools',
      title: 'Tools',
      menus: [{ label: 'BLAST', menuPath: 'Tools > BLAST', href: 'https://db.org/blast', selector: '#m1' }],
      forms: [],
    },
    {
      frameId: 12,
      isTopFrame: false,
      url: 'https://db.org/embed/blast',
      title: 'BLAST Iframe',
      menus: [],
      forms: [
        {
          action: 'https://db.org/embed/blast/run',
          method: 'POST',
          selector: '#f1',
          selects: [
            {
              label: 'Genome Version',
              selector: '#genome',
              currentValue: 'v1',
              totalOptions: 2,
              options: [
                { value: 'v1', text: 'Ref v1.0', selected: true },
                { value: 'v2', text: 'Ref v2.1 (Latest)', selected: false },
              ],
            },
          ],
          inputs: [],
          buttons: [{ text: 'Submit', selector: '#go' }],
        },
      ],
    },
  ]);

  assert.equal(merged.frameCount, 2);
  assert.equal(merged.forms[0].frameId, 12);
  const digest = buildFormDigest(merged);
  assert.match(digest, /iframe#12/);
  assert.match(digest, /Genome Version/);
  assert.match(digest, /Ref v2\.1 \(Latest\)/);

  const msgs = buildGuideMessages({
    userQuery: '应该选哪个基因组版本？',
    pageSnapshot: merged,
    siteIndex: { tools: [] },
  });
  assert.equal(msgs[0].role, 'system');
  assert.match(msgs[msgs.length - 1].content, /Genome Version/);

  const enMsgs = buildGuideMessages({
    userQuery: 'Which genome assembly should I pick?',
    pageSnapshot: merged,
    siteIndex: { tools: [] },
    language: 'en',
  });
  assert.match(enMsgs[0].content, /English/);

  const summary = summarizeWebContextForTab({
    pageSnapshot: merged,
    siteIndex: {
      origin: 'https://db.org',
      tools: [{ title: 'BLAST+', url: 'https://db.org/blast', menuPaths: ['Tools > BLAST'] }],
    },
    guideState: {
      active: true,
      summary: '设置 BLAST',
      currentIndex: 0,
      steps: [{ step_number: 1, title: '选版本', selector: '#genome' }],
    },
    userQuery: 'BLAST',
  });
  assert.equal(summary.siteOrigin, 'https://db.org');
  assert.equal(summary.topUrl, 'https://db.org/tools');
  assert.match(summary.siteToolsDigest, /BLAST\+/);
  assert.match(summary.formsDigest, /Genome Version/);
  assert.equal(summary.activeGuide.active, true);
});

test('parseGuideResponse handles fenced JSON with think block and plain text fallback', () => {
  const fenced = `<think>reasoning...</think>
  \`\`\`json
  {
    "reply": "建议选择最新版 v2.1",
    "summary": "设置参考基因组",
    "field_recommendations": [
      {
        "field_label": "Genome Version",
        "selector": "#genome",
        "frame_id": 12,
        "recommended_value": "v2",
        "recommended_label": "Ref v2.1 (Latest)",
        "reason": "最新组装注释更完整"
      }
    ],
    "guide_steps": [
      {
        "step_number": 1,
        "title": "选择版本",
        "instruction": "选 v2.1",
        "action_type": "select",
        "selector": "#genome",
        "frame_id": 12,
        "value": "v2",
        "value_label": "Ref v2.1 (Latest)"
      }
    ]
  }
  \`\`\``;

  const parsed = parseGuideResponse(fenced);
  assert.equal(parsed.reply, '建议选择最新版 v2.1');
  assert.equal(parsed.field_recommendations[0].frame_id, 12);
  assert.equal(parsed.guide_steps[0].value, 'v2');
  assert.equal(parsed.guide_steps[0].value_label, 'Ref v2.1 (Latest)');

  const fallback = parseGuideResponse('直接去顶部 Tools 菜单点击 Search 即可。');
  assert.equal(fallback.guide_steps.length, 0);
  assert.match(fallback.reply, /Tools/);
});

test('parseGuideResponse preserves Markdown prose before trailing guide block while ignoring earlier code fences', () => {
  const mixed = `已为你检索棉花基因文献，分析如下：

\`\`\`python
print("example snippet")
\`\`\`

如果要在网页上运行比对，请按以下引导操作：

\`\`\`json
{
  "summary": "打开 CottonGen BLAST",
  "recommended_tool": {
    "title": "BLAST+",
    "url": "https://www.cottongen.org/blast",
    "menu_path": "Tools > BLAST+"
  },
  "guide_steps": [
    {
      "step_number": 1,
      "title": "选择基因组",
      "instruction": "选 TM-1 v2.1",
      "action_type": "select",
      "selector": "#db",
      "frame_id": 0,
      "value": "tm1_v2"
    }
  ]
}
\`\`\``;

  const parsed = parseGuideResponse(mixed);
  assert.match(parsed.reply, /已为你检索棉花基因文献/);
  assert.match(parsed.reply, /print\("example snippet"\)/);
  assert.equal(parsed.recommended_tool.title, 'BLAST+');
  assert.equal(parsed.guide_steps.length, 1);
  assert.equal(parsed.guide_steps[0].selector, '#db');
});

test('resolveSelectLabelsInPlan replaces raw enum codes with human-readable <option> text', () => {
  const snapshot = {
    forms: [
      {
        frameId: 0,
        selects: [
          {
            selector: '#genome_id',
            options: [
              { value: '14', text: 'Gossypium hirsutum TM-1 v2.1' },
              { value: '27', text: 'Gossypium barbadense 3-79' },
            ],
          },
        ],
      },
    ],
  };
  const plan = {
    reply: '请选择参考基因组。',
    field_recommendations: [
      {
        field_label: 'Genome',
        selector: '#genome_id',
        frame_id: 0,
        recommended_value: '14',
        recommended_label: '14',
        reason: 'Standard assembly',
      },
    ],
    guide_steps: [
      {
        step_number: 1,
        title: 'Choose Genome',
        instruction: 'Select TM-1 v2.1',
        action_type: 'select',
        selector: '#genome_id',
        frame_id: 0,
        value: '14',
      },
    ],
  };

  const resolved = resolveSelectLabelsInPlan(plan, snapshot);
  assert.equal(resolved.field_recommendations[0].recommended_value, '14');
  assert.equal(resolved.field_recommendations[0].recommended_label, 'Gossypium hirsutum TM-1 v2.1');
  assert.equal(resolved.guide_steps[0].value, '14');
  assert.equal(resolved.guide_steps[0].value_label, 'Gossypium hirsutum TM-1 v2.1');
});

test('mergeFrameSnapshots & digests capture downloads, tables, sequences, and accessions across frames', () => {
  const merged = mergeFrameSnapshots([
    {
      frameId: 0,
      isTopFrame: true,
      url: 'https://www.cottongen.org/dataset/TM1',
      title: 'TM-1 Genome',
      downloads: [
        {
          url: 'https://www.cottongen.org/files/TM1.gff3.gz',
          filename: 'TM1.gff3.gz',
          label: 'Download GFF3 Annotation',
          ext: 'gff3.gz',
          selector: '#dl-gff',
        },
      ],
      tables: [],
      sequences: [
        {
          index: 0,
          selector: '#seq-pre',
          kind: 'fasta',
          label: 'GhMYB25 CDS',
          lineCount: 4,
          charCount: 180,
          preview: '>GhMYB25 ATG...',
        },
      ],
      accessions: [{ id: 'PRJNA248163', type: 'BioProject' }],
    },
    {
      frameId: 5,
      isTopFrame: false,
      url: 'https://www.cottongen.org/embed/table',
      title: 'Stats Table',
      downloads: [
        {
          url: 'https://www.cottongen.org/files/TM1.gff3.gz',
          filename: 'TM1.gff3.gz',
          label: 'Duplicate GFF3',
          ext: 'gff3.gz',
          selector: '#dup-gff',
        },
      ],
      tables: [
        {
          index: 0,
          selector: '#stats-tbl',
          caption: 'Chromosome Lengths',
          headers: ['Chr', 'Length_bp'],
          rowCount: 27,
          colCount: 2,
        },
      ],
      accessions: [
        { id: 'PRJNA248163', type: 'BioProject' },
        { id: '10.1038/ng.3309', type: 'DOI' },
      ],
    },
  ]);

  assert.equal(merged.downloads.length, 1);
  assert.equal(merged.tables.length, 1);
  assert.equal(merged.tables[0].frameId, 5);
  assert.equal(merged.sequences.length, 1);
  assert.equal(merged.accessions.length, 2);

  const dlDigest = buildDownloadsDigest(merged);
  assert.match(dlDigest, /Download GFF3 Annotation/);
  assert.match(dlDigest, /TM1\.gff3\.gz/);

  const tblDigest = buildTablesAndSequencesDigest(merged);
  assert.match(tblDigest, /Chromosome Lengths/);
  assert.match(tblDigest, /GhMYB25 CDS/);

  const accDigest = buildAccessionsDigest(merged);
  assert.match(accDigest, /BioProject: PRJNA248163/);
  assert.match(accDigest, /DOI: 10\.1038\/ng\.3309/);

  const summary = summarizeWebContextForTab({
    pageSnapshot: merged,
    siteIndex: { origin: 'https://www.cottongen.org', tools: [] },
    userQuery: '下载注释文件',
  });
  assert.match(summary.downloadsDigest, /TM1\.gff3\.gz/);
  assert.match(summary.tablesDigest, /Chromosome Lengths/);
  assert.match(summary.accessionsDigest, /PRJNA248163/);

  const msgs = buildGuideMessages({
    userQuery: '如何下载并分析这个数据集？',
    pageSnapshot: merged,
    siteIndex: { tools: [] },
  });
  const userContent = msgs[msgs.length - 1].content;
  assert.match(userContent, /TM1\.gff3\.gz/);
  assert.match(userContent, /Chromosome Lengths/);
  assert.match(userContent, /PRJNA248163/);
});
