'use strict';
// 改自 sdflow 评审页的纯函数测试。
// 直接 require 注入页面的那份 annotate.js，不另存拷贝。
const test = require('node:test');
const assert = require('node:assert/strict');
const P = require('../assets/annotate.js');

const locate = (raw, note) => P.locateNote(P.compactText(raw).text, note);

test('locateNote：前后文能分清重复的原文', () => {
  const raw = '甲浇水乙。丙浇水丁。';
  assert.equal(locate(raw, { quote: '浇水', before: '丙', after: '丁' }), 6);
  assert.equal(locate(raw, { quote: '浇水', before: '甲', after: '乙' }), 1);
});
test('locateNote：后文变了用前文，前文也变了只认唯一的原文', () => {
  assert.equal(locate('甲浇水乙。丙浇水丁。', { quote: '浇水', before: '丙', after: '变了' }), 6);
  assert.equal(locate('只有一处浇水。', { quote: '浇水', before: '变了', after: '变了' }), 4);
  assert.equal(locate('浇水和浇水', { quote: '浇水', before: '变了', after: '变了' }), -1);
  assert.equal(locate('浇水和浇水', { quote: '浇水', before: '', after: '' }), -1);
  assert.equal(locate('aaa', { quote: 'aa' }), -1);
});
test('locateNote：找不到、原文为空都返回 -1', () => {
  assert.equal(locate('甲', { quote: '乙' }), -1);
  assert.equal(locate('甲', { quote: ' ' }), -1);
});
test('locateNote：换行和缩进变了照样找得到，位置能还原到原文', () => {
  const raw = '第一段\n      浇水 两次\n';
  const at = locate(raw, { quote: '浇水两次', before: '第一段', after: '' });
  const compact = P.compactText(raw);
  assert.equal(raw.slice(compact.rawOf[at], compact.rawOf[at + 3] + 1), '浇水 两次');
});

test('joinPieces：并空白，换块换行，pre 原样', () => {
  assert.equal(P.joinPieces([
    { text: '\n    先浇 ', pre: false, breakBefore: true }, { text: '生菜', pre: false, breakBefore: false },
    { text: '  再浇\n   白菜', pre: false, breakBefore: true }, { text: 'a\n  b', pre: true, breakBefore: true },
  ]), '先浇 生菜\n再浇 白菜\na\n  b');
});

test('selectionContext：前后文各 32 字，紧邻原文', () => {
  const raw = '前'.repeat(50) + '\n  原文' + '后'.repeat(50);
  const ctx = P.selectionContext(raw, 53, '原文');
  assert.deepEqual(ctx, { quote: '原文', before: '前'.repeat(31) + ' ', after: '后'.repeat(32) });
  assert.equal(locate(raw, ctx), 50);
});
test('selectionContext：引用超过 500 字截断，后文从截断处算起', () => {
  const raw = '字'.repeat(499) + '😀尾巴'; 
  const ctx = P.selectionContext(raw, 0, raw);
  assert.equal(Array.from(ctx.quote).length, 500);
  assert.equal(ctx.after, '尾巴');
});
test('headCodepoints / tailCodepoints：不切开代理对', () => {
  assert.equal(P.headCodepoints('a😀b', 2), 'a😀');
  assert.equal(P.tailCodepoints('a😀b', 2), '😀b');
  assert.equal(P.headCodepoints('a\ud83d', 5), 'a');
  assert.equal(P.tailCodepoints('\ude00b', 5), 'b');
});

test('whereText：data-src 在前，标题在后，都没有用 id', () => {
  assert.equal(P.whereText({ src: 'plan.md#一', heading: '目标' }), 'plan.md#一 › 目标');
  assert.equal(P.whereText({ src: '', heading: '目标\n说明' }), '目标 说明');
  assert.equal(P.whereText({ src: '', heading: '', anchor: 'goal' }), '#goal');
  assert.equal(P.whereText({}), '（没有标题）');
});

const NOTE = { n: 2, id: '00112233445566aa', heading: '目标', anchor: 'goal', src: 'plan.md#一', quote: '第一行\n第二行',
  before: '前', after: '后', comment: '# 不是标题\n改短', inFigure: false, copied: true };
const COPY = { title: '方案', pagePath: 'docs/a.html', notesPath: 'docs/a.review-notes.md', versionText: '页面第 2 版',
  version: { page: 2, docs: [{ label: '方案', path: 'plan.md', rev: 1 }] }, copiedAt: '2026-01-02 03:04:05', notes: [NOTE] };

test('buildCopyText：全文格式', () => {
  const lines = P.buildCopyText(COPY).split('\n');
  assert.deepEqual(lines.slice(0, 15), [
    '请用 figure-page 处理：先把下面全文原样追加到 `docs/a.review-notes.md`（不存在则新建），再逐条处理这些意见。',
    '', '# 评审意见 · 方案', '', '页面：`docs/a.html`', '版本：页面第 2 版', '复制于：2026-01-02 03:04:05',
    '', '## 2. plan.md#一 › 目标', '', '> 第一行', '> 第二行', '', '\\# 不是标题', '改短',
  ]);
  assert.deepEqual([lines[15], lines[16], lines[18]], ['', '```json', '```']);
  const { copied, ...expected } = NOTE;
  assert.deepEqual(JSON.parse(lines[17]), { v: 1, tool: 'figure-page', page: 'docs/a.html', version: COPY.version,
    copied_at: '2026-01-02 03:04:05', notes: [expected] });
});
test('buildCopyText：围栏比内容里最长的反引号串长', () => {
  const text = P.buildCopyText({ ...COPY, notes: [{ ...NOTE, comment: '`````' }] });
  assert.match(text, /\n``````json\n\{.*\}\n``````\n$/);
});

const DATA = { tool: 'figure-page', page: 'a.html', notes_path: 'a.review-notes.md', title: 'T', revision: { n: 3 },
  docs: [{ label: '方案', path: 'plan.md', rev: 2, sha256: 'x' }], version_text: { all: '页面第 3 版' },
  saved_notes: [{ ...NOTE }, { quote: 'q', comment: 'c', id: '坏 id' }, { quote: 1 }],
  dispositions: { '00112233445566aa': { action: '采纳', detail: '改了' }, bad: { action: 1 } } };

test('parseData：取出版本、意见、处置，丢掉不合格的意见', () => {
  const d = P.parseData(JSON.stringify(DATA));
  assert.deepEqual(d.version, { page: 3, docs: [{ label: '方案', path: 'plan.md', rev: 2 }] });
  assert.deepEqual(d.saved.map((n) => n.key), ['00112233445566aa', 'idx-1']);
  assert.equal(P.dispositionText(d.dispositions['00112233445566aa']), '采纳：改了');
  assert.equal(d.dispositions.bad, undefined);
  assert.equal(d.dispositions.constructor, undefined);
});
test('parseData：坏数据返回 null，不抛错', () => {
  for (const text of ['', '{', 'null', '[]', '{}', JSON.stringify({ ...DATA, tool: 'x' })]) assert.equal(P.parseData(text), null);
});
test('dispositionText：编号、说明、没有处置', () => {
  assert.equal(P.dispositionText({ action: '转 issue', issue: '12', detail: '以后做' }), '转 issue 12：以后做');
  assert.equal(P.dispositionText(undefined), '未记录处置');
});

test('mergeNotes：已落盘的同一条不重复显示，改过没复制的两条都显示', () => {
  const saved = [{ id: 'a', quote: 'q', comment: '旧' }, { id: '', quote: 'q2', comment: 'c2' }];
  const pick = (staged) => P.mergeNotes([staged], saved).map((v) => v.modified);
  assert.deepEqual(pick({ id: 'a', quote: 'q', comment: '旧', copied: false }), []);
  assert.deepEqual(pick({ id: 'a', quote: 'q', comment: '新', copied: true }), []);
  assert.deepEqual(pick({ id: 'a', quote: 'q', comment: '新', copied: false }), [true]);
  assert.deepEqual(pick({ id: 'b', quote: 'q2', comment: 'c2', copied: false }), []);
  assert.deepEqual(pick({ id: 'c', quote: 'q', comment: '旧', copied: false }), [false]);
});

test('idFromBytes / isNoteId / formatLocalTime', () => {
  const id = P.idFromBytes(new Uint8Array([0, 1, 255, 16, 0, 0, 0, 10]));
  assert.equal(id, '0001ff100000000a');
  assert.ok(P.isNoteId(id) && !P.isNoteId('xyz') && !P.isNoteId(null));
  assert.equal(P.formatLocalTime(new Date(2026, 0, 2, 3, 4, 5)), '2026-01-02 03:04:05');
});
