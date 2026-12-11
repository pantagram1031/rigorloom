import assert from "node:assert/strict";
import test from "node:test";

const wpsI18n = await import("../src/i18n/v2/wps.ts");
const titles = await import("../src/workspace/titles.ts");
const dates = await import("../src/workspace/dates.ts");

// ─── workspace/titles.ts ─────────────────────────────────────────────────────

test("titles resolves bundled sample forms identically across recents, tabs, and window title", () => {
  const corpus = [
    {
      name: "forms/converted/gianmun-byeolji-1ho.hwpx",
      path: "/repo/tests/corpus/forms/converted/gianmun-byeolji-1ho.hwpx",
      size: 12000,
    },
    {
      name: "probes/render-check-01.hwpx",
      path: "/repo/tests/corpus/probes/render-check-01.hwpx",
      size: 4000,
    },
    {
      name: "table-break-probe.hwpx",
      path: "/repo/tests/corpus/forms/converted/table-break-probe.hwpx",
      size: 4000,
    },
    {
      name: "forms/gianmun-byeolji-1ho.hwp",
      path: "/repo/tests/corpus/forms/gianmun-byeolji-1ho.hwp",
      size: 10000,
    },
  ];

  // Fixtures hidden and redundant .hwp twin removed
  const visible = titles.visibleSampleForms(corpus, true);
  assert.equal(visible.length, 1);
  assert.equal(visible[0].name, "forms/converted/gianmun-byeolji-1ho.hwpx");
  assert.equal(titles.isHiddenCorpusFixture("render-check-01.hwpx"), true);
  assert.equal(titles.isHiddenCorpusFixture("table-break-probe.hwpx"), true);
  assert.equal(titles.isHiddenCorpusFixture("gianmun-byeolji-1ho.hwpx"), false);

  // Same canonical title from corpus list AND from raw recent path before corpus loads
  const fromCorpus = titles.resolveDocumentTitle({
    path: "/repo/tests/corpus/forms/converted/gianmun-byeolji-1ho.hwpx",
    corpusFiles: corpus,
    language: "ko",
  });
  const fromRecentPath = titles.resolveDocumentTitle({
    path: "/repo/tests/corpus/forms/converted/gianmun-byeolji-1ho.hwpx",
    language: "ko",
  });
  assert.equal(fromCorpus.displayName, fromRecentPath.displayName);
  assert.equal(fromCorpus.isSampleForm, true);
  assert.equal(fromCorpus.extension, "");
  assert.equal(fromCorpus.extensionLabel, "HWPX");
  assert.equal(
    titles.formatWindowTitle(fromCorpus, "ko"),
    `${fromCorpus.displayName} — Rigorloom`,
  );
  assert.equal(titles.formatWindowTitle(null, "ko"), "Rigorloom");
});

test("titles splits user file stem + dimmed extension and disambiguates duplicate names", () => {
  const docA = titles.resolveDocumentTitle({
    path: "/home/user/문서/2026/발송/기안문.hwpx",
    language: "ko",
  });
  const docB = titles.resolveDocumentTitle({
    path: "/home/user/문서/2026/수신/기안문.hwpx",
    language: "ko",
  });
  const docC = titles.resolveDocumentTitle({
    path: "/home/user/문서/협조요청_개요.md",
    language: "ko",
  });

  assert.equal(docA.stem, "기안문");
  assert.equal(docA.extension, ".hwpx");
  assert.equal(docA.displayName, "기안문.hwpx");
  assert.equal(docA.extensionLabel, "HWPX");
  assert.equal(docA.isSampleForm, false);

  const disambiguated = titles.disambiguateDocumentTitles([
    { title: docA, path: "/home/user/문서/2026/발송/기안문.hwpx" },
    { title: docB, path: "/home/user/문서/2026/수신/기안문.hwpx" },
    { title: docC, path: "/home/user/문서/협조요청_개요.md" },
  ]);
  assert.equal(disambiguated[0].title.disambiguator, "발송");
  assert.equal(disambiguated[1].title.disambiguator, "수신");
  assert.equal(disambiguated[2].title.disambiguator, "");

  // When immediate parent folders also match, climb one segment higher
  const deepDup = titles.disambiguateDocumentTitles([
    { title: docA, path: "/home/user/문서/2025/발송/기안문.hwpx" },
    { title: docB, path: "/home/user/문서/2026/발송/기안문.hwpx" },
  ]);
  assert.equal(deepDup[0].title.disambiguator, "2025/발송");
  assert.equal(deepDup[1].title.disambiguator, "2026/발송");

  // Untitled fallback
  const untitledKo = titles.resolveDocumentTitle({ name: "", language: "ko" });
  const untitledEn = titles.resolveDocumentTitle({ name: "  ", language: "en" });
  assert.equal(untitledKo.displayName, wpsI18n.tWps("wps_untitled_document", "ko"));
  assert.equal(untitledEn.displayName, "Untitled document");

  // Supported workspace extensions
  assert.equal(titles.isSupportedWorkspaceExtension("a.hwpx"), true);
  assert.equal(titles.isSupportedWorkspaceExtension("a.HWP"), true);
  assert.equal(titles.isSupportedWorkspaceExtension("a.docx"), true);
  assert.equal(titles.isSupportedWorkspaceExtension("a.md"), true);
  assert.equal(titles.isSupportedWorkspaceExtension("a.exe"), false);
  assert.equal(titles.isSupportedWorkspaceExtension("a.txt"), false);

  // Breadcrumb never exposes /home/user when root is supplied
  assert.equal(
    titles.formatFolderBreadcrumb(
      "/home/user/문서/기록관리과/2026 협조/기안문.hwpx",
      "/home/user/문서",
    ),
    "문서 › 기록관리과 › 2026 협조",
  );
});

// ─── workspace/dates.ts ──────────────────────────────────────────────────────

test("dates enforces one canonical date format across the entire app", () => {
  // 2026-11-17T04:13:00Z = 2026-11-17 13:13 KST (Asia/Seoul)
  const sampleIso = "2026-11-17T04:13:00Z";
  assert.equal(
    dates.formatAppDateTime(sampleIso, "ko", { timeZone: "Asia/Seoul" }),
    "11월 17일 오후 1:13",
  );
  assert.equal(
    dates.formatAppDateTime(sampleIso, "en", { timeZone: "Asia/Seoul" }),
    "Nov 17, 1:13 PM",
  );

  // 2026-11-19T05:31:00Z = 2026-11-19 14:31 KST
  const approvalIso = "2026-11-19T05:31:00Z";
  assert.equal(
    dates.formatAppDateTime(approvalIso, "ko", { timeZone: "Asia/Seoul" }),
    "11월 19일 오후 2:31",
  );
  assert.equal(
    dates.formatAppTime(approvalIso, "ko", { timeZone: "Asia/Seoul" }),
    "오후 2:31",
  );
  assert.equal(
    dates.formatAppTime(approvalIso, "en", { timeZone: "Asia/Seoul" }),
    "2:31 PM",
  );

  // Midnight (00:05) -> 오전 12:05 and Noon (12:05) -> 오후 12:05, single-digit month/day
  assert.equal(
    dates.formatAppDateTime("2026-01-05T00:05:00Z", "ko", { timeZone: "UTC" }),
    "1월 5일 오전 12:05",
  );
  assert.equal(
    dates.formatAppDateTime("2026-01-05T12:05:00Z", "ko", { timeZone: "UTC" }),
    "1월 5일 오후 12:05",
  );
  assert.equal(
    dates.formatAppDateTime("2026-01-05T00:05:00Z", "en", { timeZone: "UTC" }),
    "Jan 5, 12:05 AM",
  );

  // Never returns relative strings, ISO strings, or "Invalid Date"
  assert.equal(dates.formatAppDateTime("not-a-date", "ko"), "");
  assert.equal(dates.formatAppDateTime(null, "ko"), "");
  assert.equal(dates.formatAppDateTime(NaN, "ko"), "");
  assert.equal(
    dates.formatHistoryDateTime(undefined, "ko"),
    wpsI18n.tWps("wps_date_unknown", "ko"),
  );
  assert.equal(
    dates.formatAppDateTime(sampleIso, "ko", {
      timeZone: "Asia/Seoul",
      fixedTime: "11월 19일 오후 2:31",
    }),
    "11월 19일 오후 2:31",
  );
});
