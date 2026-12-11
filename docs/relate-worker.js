import init, { RelateDb } from './vendor/relate-wasm/relate.js';

let db = null;
let bootMs = 0;
let searchVocab = null;

function normalizeAdNumber(raw) {
  const s = String(raw || '').trim();
  if (!s) return '';
  const m = s.match(/\b(?:AD\s*)?((?:1[89]\d{2}|2\d{3}|\d{2})-\d{2}-\d{2}(?:\s*R\d+)?)\b/i);
  const token = (m ? m[1] : s).toUpperCase().replace(/\s+/g, '');
  if (!token.includes('-')) return token;
  const idx = token.indexOf('-');
  const head = token.slice(0, idx);
  const rest = token.slice(idx + 1);
  if (head.length === 2 && /^\d{2}$/.test(head)) {
    const prefix = parseInt(head, 10) >= 30 ? '19' : '20';
    return `${prefix}${head}-${rest}`;
  }
  return token;
}

function isValidIsoDate(s) {
  if (!s || !/^\d{4}-\d{2}-\d{2}$/.test(s)) return false;
  const [y, m, d] = s.split('-').map(n => parseInt(n, 10));
  const dt = new Date(Date.UTC(y, m - 1, d));
  return dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d;
}

function sanitizeLucene(raw) {
  const folded = String(raw || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '');
  const terms = (folded.match(/[A-Za-z0-9]+/g) || []).filter(t => !/^(?:AND|OR|NOT|TO)$/i.test(t));
  return terms.map(t => t.toLowerCase()).join(' ');
}

function embedQueryOfflineJs(raw) {
  if (!searchVocab || !searchVocab.centroids) return null;
  const dim = Number(searchVocab.dimensions || 64);
  const idf = searchVocab.idf || {};
  const centroids = searchVocab.centroids;
  const folded = String(raw || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const toks = folded.match(/[a-z0-9][a-z0-9-]{1,}/g) || [];
  const vec = new Array(dim).fill(0);
  let hits = 0;
  for (const tok of toks) {
    if (centroids[tok]) {
      const w = Number(idf[tok] || 1.0);
      const c = centroids[tok];
      for (let i = 0; i < dim; i++) vec[i] += w * Number(c[i] || 0);
      hits += 1;
    } else if (tok.includes('-')) {
      for (const sub of tok.split('-')) {
        if (centroids[sub]) {
          const w = Number(idf[sub] || 1.0) * 0.7;
          const c = centroids[sub];
          for (let i = 0; i < dim; i++) vec[i] += w * Number(c[i] || 0);
          hits += 1;
        }
      }
    }
  }
  if (!hits) return null;
  const norm = Math.sqrt(vec.reduce((s, v) => s + v * v, 0)) || 1.0;
  return vec.map(v => +(v / norm).toFixed(5));
}

function normalizeModel(raw) {
  let s = String(raw || '').trim().replace(/\s+/g, ' ').replace(/\*+$/, '');
  if (!s) return '';
  s = s.replace(/^(?:Avco|Textron)\s+Lycoming\b(?:\s+Engines)?/i, 'Lycoming');
  s = s.replace(/^Lycoming\s+Engines\b/i, 'Lycoming');
  s = s.replace(/^LYC\b/i, 'Lycoming');
  s = s.replace(/^Teledyne\s+Continental(?:\s+Motors)?\b/i, 'Continental');
  s = s.replace(/^Continental\s+(?:Motors|Aerospace(?:\s+Technologies)?|Engines)\b/i, 'Continental');
  s = s.replace(/^(?:CONT|TCM|TELED)\b/i, 'Continental');
  s = s.replace(/^(?:Bombardier|BRP)[-\s]*(?:Rotax|Powertrain)\b/i, 'Rotax');
  s = s.replace(/^Rotax\s+ROTAX/i, 'Rotax ');
  s = s.replace(/^(?:Thielert|THIELT|Technify(?:\s+Motors)?)\b/i, 'Continental');
  s = s.replace(/^AUSTRO\b(?!\s+Engine\b)/i, 'Austro Engine');
  s = s.replace(/^HARTZL\b/i, 'Hartzell');
  s = s.replace(/^MCAULY\b/i, 'McCauley');
  s = s.replace(/^SNSNCH\b/i, 'Sensenich');
  s = s.replace(/\s+SERIES$/i, '');
  s = s.replace(/\b0-?(\d{3,4})(?:-?([A-Z]\w*))?\b/g, (_, n, suf) => `O-${n}${suf ? '-' + suf : ''}`);
  if (s.includes('/') && !/\b[A-Z]?\d[A-Z]\d{3}\//.test(s)) {
    s = s.replace(/\/[A-Z0-9-]+$/i, '');
  }
  s = s.replace(/\bTAE\s*(\d{3})-?(\d{2})-?(\d{2,3})\b/gi, 'TAE $1-$2-$3');
  s = s.replace(
    /\b(AEIO|AIO|GO|GSO|GTSIO|HIO|HO|IGSO|IGO|IO|IOF|IVO|LHIO|LIO|LO|LTIO|LTSIO|LTO|O|SO|TEO|TIGO|TIO|TIVO|TO|TSIO|TSIOF|TVO|VO|VSO)(?:[-\s]+)?(\d{3,4})(?:-?([A-Z]\w*))?\b/gi,
    (_, pfx, num, suf) => `${pfx}-${num}${suf ? '-' + suf : ''}`
  );
  s = s.replace(/\bHC([CEFM]\d[A-Z]{2})-?([A-Z0-9]+)\b/gi, 'HC-$1-$2');
  s = s.replace(/\bHC([CEFM]\d[A-Z]+)\b/gi, 'HC-$1');
  s = s.replace(/\b(91[2456])\s+(ULS|UL|IS|ISC\d?|A\d?|F\d?|S\d?)\b/gi, '$1$2');
  return s;
}

function runCypher(statement, params = null) {
  if (!db) throw new Error('Relate WASM not initialized');
  const raw = db.execute(statement, params ? JSON.stringify(params) : null);
  const parsed = JSON.parse(raw);
  if (parsed.error) throw new Error(parsed.error);
  return parsed;
}

const SHORT_M_EXPR = "replace(replace(replace(toLower(m.name), 'lycoming ', ''), 'continental ', ''), 'rotax ', '')";
function buildModelMatchExpr(paramName = '$model') {
  return (
    `(toLower(m.name) = toLower(${paramName}) ` +
    `OR toLower(m.name) ENDS WITH (' ' + toLower(${paramName})) ` +
    `OR toLower(m.name) STARTS WITH (toLower(${paramName}) + '-') ` +
    `OR toLower(m.name) CONTAINS (' ' + toLower(${paramName}) + '-') ` +
    `OR toLower(${paramName}) STARTS WITH (toLower(m.name) + '-') ` +
    `OR toLower(' ' + ${paramName}) CONTAINS (' ' + ${SHORT_M_EXPR} + '-') ` +
    `OR (toLower(m.name) STARTS WITH 'rotax 91' ` +
    `AND (toLower(m.name) ENDS WITH '2a' OR toLower(m.name) ENDS WITH '2f' OR toLower(m.name) ENDS WITH '2s' OR toLower(m.name) ENDS WITH '4f') ` +
    `AND toLower(${paramName}) IN [toLower(m.name) + '1', toLower(m.name) + '2', toLower(m.name) + '3', toLower(m.name) + '4']))`
  );
}

const MODEL_EXPR = buildModelMatchExpr('$model');

async function bootGraph(seed) {
  const t0 = performance.now();
  searchVocab = seed.search_vocab || null;
  await init();
  db = new RelateDb();
  db.begin();
  runCypher(
    `UNWIND $ads AS a
     MERGE (ad:AD {number: a.number})
     SET ad.title = a.title,
         ad.summary = a.summary,
         ad.body_snippet = a.body_snippet,
         ad.effective = date(a.effective),
         ad.effective_str = a.effective,
         ad.in_corpus = coalesce(a.in_corpus, true),
         ad.source_url = a.source_url,
         ad.manufacturer = a.manufacturer,
         ad.urgency_tier = coalesce(a.urgency_tier, 'STANDARD'),
         ad.sdr_count = coalesce(a.sdr_count, 0),
         ad.sdr_sample = coalesce(a.sdr_sample, ''),
         ad.compliance_interval = a.compliance_interval,
         ad.terminating_action = coalesce(a.terminating_action, false),
         ad.missing_field_hint = a.missing_field_hint
     FOREACH (vec IN CASE WHEN a.embedding IS NOT NULL THEN [a.embedding] ELSE [] END |
       SET ad.embedding = vec
     )`,
    { ads: seed.ads || [] }
  );
  runCypher(
    `UNWIND $ads AS a
     MATCH (ad:AD {number: a.number})
     UNWIND coalesce(a.models, []) AS mname
     MERGE (m:EngineModel {name: mname})
     MERGE (ad)-[:APPLIES_TO]->(m)`,
    { ads: seed.ads || [] }
  );
  runCypher(
    `UNWIND $sups AS s
     MERGE (a:AD {number: s.from_ad})
     MERGE (b:AD {number: s.to_ad})
     WITH a, b, s
     FOREACH (_ IN CASE WHEN s.rel = 'RESCINDS' THEN [1] ELSE [] END |
       MERGE (a)-[:RESCINDS {clause: coalesce(s.clause, '')}]->(b)
     )
     FOREACH (_ IN CASE WHEN s.rel = 'AMENDS' THEN [1] ELSE [] END |
       MERGE (a)-[:AMENDS {clause: coalesce(s.clause, '')}]->(b)
     )
     FOREACH (_ IN CASE WHEN s.rel <> 'RESCINDS' AND s.rel <> 'AMENDS' THEN [1] ELSE [] END |
       MERGE (a)-[:SUPERSEDES {clause: coalesce(s.clause, '')}]->(b)
     )`,
    { sups: seed.supersedes || [] }
  );
  runCypher(
    `UNWIND $rules AS r
     MATCH (ad:AD {number: r.ad_number})
     MERGE (sb:ServiceBulletin {id: coalesce(r.sb_id, 'SB-' + r.ad_number)})
     MERGE (p:Part {pn: r.pn})
     SET p.sdr_count = coalesce(r.sdr_count, p.sdr_count, 0)
     MERGE (ad)-[:MANDATES]->(sb)
     CREATE (sb)-[:CALLS_OUT {
       source_ad: r.ad_number,
       condition_field: r.condition_field,
       cutoff_date: r.cutoff_date,
       comparator: r.comparator,
       ship_date_start: r.ship_date_start,
       ship_date_end: r.ship_date_end,
       serial_range: r.serial_range
     }]->(p)`,
    { rules: seed.part_rules || [] }
  );
  runCypher(
    `UNWIND $ac AS x
     MERGE (a:AircraftType {name: x.aircraft})
     MERGE (m:EngineModel {name: x.engine_model})
     MERGE (a)-[r:POWERED_BY]->(m)
     SET r.observed_count = coalesce(x.observed_count, 0),
         r.source = coalesce(x.source, '')`,
    { ac: seed.aircraft_types || [] }
  );
  runCypher(
    `UNWIND $ea AS e
     MERGE (d:AuthorityDirective {ad_number: e.ad_number, agency: coalesce(e.agency, 'EASA')})
     SET d.kind = e.kind,
         d.agency = coalesce(e.agency, 'EASA'),
         d.effective_str = e.effective,
         d.subject = e.subject,
         d.type_designation = e.type_designation,
         d.superseded_by_faa = e.superseded_by_faa,
         d.superseded_by_easa = e.superseded_by_easa,
         d.source_url = e.source_url,
         d.mirrors_faa = e.mirrors_faa
     WITH d, e
     FOREACH (mname IN coalesce(e.models, []) |
       MERGE (m:EngineModel {name: mname})
       MERGE (d)-[:APPLIES_TO]->(m)
     )
     WITH d, e
     FOREACH (faa IN CASE WHEN e.mirrors_faa IS NOT NULL AND e.mirrors_faa <> '' THEN [e.mirrors_faa] ELSE [] END |
       MERGE (a:AD {number: faa})
       MERGE (d)-[:MIRRORS]->(a)
     )`,
    { ea: seed.easa || [] }
  );
  runCypher(
    `UNWIND $ms AS s
     MERGE (m:EngineModel {name: s.model})
     SET m.sdr_count = coalesce(s.sdr_count, 0),
         m.cadors_count = coalesce(s.cadors_count, 0),
         m.cadors_accidents = coalesce(s.cadors_accidents, 0),
         m.cadors_fatalities = coalesce(s.cadors_fatalities, 0),
         m.cadors_powerplant_events = coalesce(s.cadors_powerplant_events, 0),
         m.sdr_per_100k_fleet_hours = coalesce(s.sdr_per_100k_fleet_hours, 0.0)`,
    { ms: seed.model_signals || [] }
  );
  runCypher(
    `CREATE FULLTEXT INDEX ad_text_ft IF NOT EXISTS FOR (a:AD) ON EACH [a.number, a.title, a.summary, a.body_snippet, a.manufacturer]`
  );
  runCypher(
    `CREATE FULLTEXT INDEX easa_text_ft IF NOT EXISTS FOR (d:AuthorityDirective) ON EACH [d.ad_number, d.subject, d.type_designation]`
  );
  try {
    const dim = Number((searchVocab && searchVocab.dimensions) || 64);
    runCypher(
      `CREATE VECTOR INDEX ad_emb_idx IF NOT EXISTS FOR (a:AD) ON (a.embedding) OPTIONS {indexConfig: {\`vector.dimensions\`: ${dim}, \`vector.similarity_function\`: 'cosine'}}`
    );
  } catch (err) {
    if (typeof console !== 'undefined' && console.warn) {
      console.warn('Vector index setup fallback:', err && err.message ? err.message : err);
    }
  }
  db.commit();
  bootMs = +(performance.now() - t0).toFixed(1);
  const counts = runCypher(
    `OPTIONAL MATCH (a:AD) WITH count(a) AS ads
     OPTIONAL MATCH (e:AuthorityDirective) WITH ads, count(e) AS easa
     OPTIONAL MATCH (ac:AircraftType) RETURN ads, easa, count(ac) AS aircraft`
  ).rows[0] || { ads: 0, easa: 0, aircraft: 0 };
  return { bootMs, counts };
}

function queryGraph(payload) {
  const t0 = performance.now();
  const rawAsOf = (payload.asOf || '2026-11-28').trim();
  if (!isValidIsoDate(rawAsOf)) {
    return {
      wasmMs: +(performance.now() - t0).toFixed(1),
      bootMs,
      resolvedModel: '',
      resolvedEngines: [],
      cypher: '-- Invalid asOf date',
      rows: [],
      easaHits: [],
      telemetry: { model_sdr_count: 0, model_cadors_count: 0, part_sdr_count: 0 },
      fulltextResult: null,
    };
  }
  const asOf = rawAsOf;
  const part = (payload.part || '').trim().toUpperCase();
  const aircraft = (payload.aircraft || '').trim();
  const adNumber = normalizeAdNumber(payload.adNumber || '');
  let model = normalizeModel(payload.model || '');
  let resolvedModels = model ? [model] : [];
  let resolvedEngines = [];

  if (aircraft && !model) {
    let acRows = runCypher(
      `MATCH (ac:AircraftType)-[r:POWERED_BY]->(m:EngineModel)
       WHERE toLower(ac.name) = toLower($aircraft)
       RETURN ac.name AS aircraft, m.name AS engine_model,
              coalesce(r.observed_count, 0) AS observed_count, coalesce(r.source, '') AS source
       ORDER BY observed_count DESC`,
      { aircraft }
    ).rows;
    if (!acRows.length) {
      acRows = runCypher(
        `MATCH (ac:AircraftType)-[r:POWERED_BY]->(m:EngineModel)
         WHERE toLower(ac.name) CONTAINS toLower($aircraft)
         RETURN ac.name AS aircraft, m.name AS engine_model,
                coalesce(r.observed_count, 0) AS observed_count, coalesce(r.source, '') AS source
         ORDER BY observed_count DESC`,
        { aircraft }
      ).rows;
    }
    resolvedEngines = acRows;
    if (!acRows.length) {
      return {
        wasmMs: +(performance.now() - t0).toFixed(1),
        bootMs,
        resolvedModel: '',
        resolvedEngines: [],
        cypher: '-- Aircraft outside pinned piston registry',
        rows: [],
        easaHits: [],
        telemetry: { model_sdr_count: 0, model_cadors_count: 0, part_sdr_count: 0 },
        fulltextResult: null,
      };
    }
    resolvedModels = [...new Set(acRows.map(r => normalizeModel(r.engine_model)).filter(Boolean))];
    model = resolvedModels.join(' | ');
  }

  const singleAdCypher =
    "MATCH (ad:AD {number: $adNumber}) " +
    "OPTIONAL MATCH p1 = (newer:AD)-[:SUPERSEDES|RESCINDS*1..6]->(ad) " +
    "  WHERE all(x IN nodes(p1) WHERE x.effective <= date($asOf)) " +
    "OPTIONAL MATCH (ad)-[:MANDATES]->(sb:ServiceBulletin)-[c2:CALLS_OUT]->(pt:Part) " +
    "WHERE c2 IS NULL OR (coalesce(c2.source_ad, ad.number) = ad.number AND ($part = '' OR pt.pn = $part)) " +
    "RETURN ad.number AS ad_number, toString(ad.effective) AS effective, ad.title AS title, " +
    "ad.sdr_count AS ad_sdr_count, pt.pn AS pn, c2.condition_field AS condition_field, " +
    "toString(c2.cutoff_date) AS cutoff_date, c2.comparator AS comparator, " +
    "c2.ship_date_start AS ship_date_start, c2.ship_date_end AS ship_date_end, c2.serial_range AS serial_range, " +
    "newer.number AS superseded_by_ad";

  const complianceCypher =
    "MATCH (ad:AD) " +
    "WHERE ad.effective <= date($asOf) AND coalesce(ad.in_corpus, true) = true " +
    "  AND NOT EXISTS { MATCH sp = (n:AD)-[:SUPERSEDES|RESCINDS*1..6]->(ad) WHERE all(x IN nodes(sp) WHERE x.effective <= date($asOf)) } " +
    `  AND ($model = '' OR EXISTS { (ad)-[:APPLIES_TO]->(m:EngineModel) WHERE ${MODEL_EXPR} }) ` +
    "  AND ($part = '' OR EXISTS { (ad)-[:MANDATES]->(:ServiceBulletin)-[c:CALLS_OUT]->(p:Part) WHERE p.pn = $part AND coalesce(c.source_ad, ad.number) = ad.number }) " +
    "OPTIONAL MATCH (ad)-[:MANDATES]->(sb:ServiceBulletin)-[c2:CALLS_OUT]->(pt:Part) " +
    "WHERE c2 IS NULL OR (coalesce(c2.source_ad, ad.number) = ad.number AND ($part = '' OR pt.pn = $part)) " +
    "RETURN ad.number AS ad_number, toString(ad.effective) AS effective, ad.title AS title, " +
    "ad.sdr_count AS ad_sdr_count, pt.pn AS pn, c2.condition_field AS condition_field, " +
    "toString(c2.cutoff_date) AS cutoff_date, c2.comparator AS comparator, " +
    "c2.ship_date_start AS ship_date_start, c2.ship_date_end AS ship_date_end, c2.serial_range AS serial_range " +
    "ORDER BY effective DESC, ad_number DESC LIMIT 500";

  let activeCypher = complianceCypher;
  let rows = [];
  if (adNumber) {
    activeCypher = singleAdCypher;
    rows = runCypher(singleAdCypher, { adNumber, asOf, part }).rows;
  } else if (resolvedModels.length || part) {
    const modelsToRun = resolvedModels.length ? resolvedModels : [''];
    const seenWire = new Set();
    for (const mItem of modelsToRun) {
      const mRows = runCypher(complianceCypher, { asOf, model: mItem, part }).rows;
      for (const r of mRows) {
        const key = `${r.ad_number}|${r.pn || ''}|${r.condition_field || ''}|${r.ship_date_start || ''}|${r.ship_date_end || ''}|${r.cutoff_date || ''}|${r.serial_range || ''}`;
        if (!seenWire.has(key)) {
          seenWire.add(key);
          rows.push(r);
        }
      }
    }
  }

  const activeAds = [...new Set(rows.map(r => r.ad_number).filter(Boolean))];
  if (adNumber && !activeAds.includes(adNumber)) activeAds.push(adNumber);

  const easaSeen = new Map();
  for (const mItem of resolvedModels) {
    const mHits = runCypher(
      `MATCH (e:AuthorityDirective)-[:APPLIES_TO]->(m:EngineModel)
       WHERE ${MODEL_EXPR}
       RETURN DISTINCT e.ad_number AS ad_number, coalesce(e.agency, 'EASA') AS agency, e.kind AS kind, e.effective_str AS effective,
              e.subject AS subject, e.source_url AS source_url, e.mirrors_faa AS mirrors_faa
       ORDER BY effective DESC LIMIT 16`,
      { model: mItem }
    ).rows;
    for (const r of mHits) {
      const k = `${r.agency || 'EASA'}:${r.ad_number}`;
      if (!easaSeen.has(k)) easaSeen.set(k, r);
    }
  }
  if (activeAds.length) {
    const mirrorHits = runCypher(
      `MATCH (e:AuthorityDirective)-[:MIRRORS]->(a:AD)
       WHERE a.number IN $ads
       RETURN DISTINCT e.ad_number AS ad_number, coalesce(e.agency, 'EASA') AS agency, e.kind AS kind, e.effective_str AS effective,
              e.subject AS subject, e.source_url AS source_url, e.mirrors_faa AS mirrors_faa
       ORDER BY effective DESC LIMIT 16`,
      { ads: activeAds }
    ).rows;
    for (const r of mirrorHits) {
      const k = `${r.agency || 'EASA'}:${r.ad_number}`;
      if (!easaSeen.has(k)) easaSeen.set(k, r);
    }
  }
  const easaHits = [...easaSeen.values()].slice(0, 16);

  let telemetry = {
    model_sdr_count: 0,
    model_cadors_count: 0,
    model_cadors_accidents: 0,
    model_cadors_fatalities: 0,
    model_cadors_powerplant_events: 0,
    sdr_per_100k_fleet_hours: 0,
    part_sdr_count: 0,
  };
  if (resolvedModels.length) {
    const mr = runCypher(
      `MATCH (m:EngineModel) WHERE ${MODEL_EXPR}
       RETURN sum(coalesce(m.sdr_count, 0)) AS sdr_count,
              sum(coalesce(m.cadors_count, 0)) AS cadors_count,
              sum(coalesce(m.cadors_accidents, 0)) AS cadors_accidents,
              sum(coalesce(m.cadors_fatalities, 0)) AS cadors_fatalities,
              sum(coalesce(m.cadors_powerplant_events, 0)) AS cadors_powerplant_events,
              max(coalesce(m.sdr_per_100k_fleet_hours, 0.0)) AS sdr_per_100k_fleet_hours`,
      { model: resolvedModels[0] }
    ).rows[0];
    if (mr) {
      telemetry.model_sdr_count = Number(mr.sdr_count || 0);
      telemetry.model_cadors_count = Number(mr.cadors_count || 0);
      telemetry.model_cadors_accidents = Number(mr.cadors_accidents || 0);
      telemetry.model_cadors_fatalities = Number(mr.cadors_fatalities || 0);
      telemetry.model_cadors_powerplant_events = Number(mr.cadors_powerplant_events || 0);
      telemetry.sdr_per_100k_fleet_hours = Number(mr.sdr_per_100k_fleet_hours || 0);
    }
  }
  if (part) {
    const pr = runCypher(
      `MATCH (p:Part {pn: $part}) RETURN coalesce(p.sdr_count, 0) AS sdr_count`,
      { part }
    ).rows[0];
    if (pr) telemetry.part_sdr_count = Number(pr.sdr_count || 0);
  }

  let fulltextResult = null;
  const rawFt = (payload.fulltext || '').trim();
  const ftClean = sanitizeLucene(rawFt);
  if (rawFt && !ftClean) {
    fulltextResult = {
      query: rawFt,
      searchMode: 'Sanitized Empty Query (operators/punctuation stripped)',
      active_hits: [],
      superseded_traps_filtered: [],
      easa_hits: [],
    };
  } else if (ftClean) {
    const bm25Rows = runCypher(
      `CALL db.index.fulltext.queryNodes('ad_text_ft', $q) YIELD node, score
       WITH node AS ad, score
       WHERE coalesce(ad.in_corpus, true) = true AND ad.effective <= date($asOf)
       OPTIONAL MATCH sp = (newer:AD)-[:SUPERSEDES|RESCINDS*1..12]->(ad)
       WHERE newer.number <> ad.number AND all(x IN nodes(sp) WHERE x.effective <= date($asOf))
       WITH ad, score, collect(DISTINCT newer.number) AS replaced_by
       RETURN ad.number AS ad_number, ad.title AS title, ad.effective_str AS effective,
              score, replaced_by, size(replaced_by) > 0 AS is_superseded
       ORDER BY score DESC LIMIT 12`,
      { q: ftClean, asOf }
    ).rows;
    let vecRows = [];
    const qVec = embedQueryOfflineJs(payload.fulltext || '');
    if (qVec) {
      try {
        vecRows = runCypher(
          `CALL db.index.vector.queryNodes('ad_emb_idx', 12, $qvec) YIELD node, score
           WITH node AS ad, score
           WHERE coalesce(ad.in_corpus, true) = true AND ad.effective <= date($asOf)
           OPTIONAL MATCH sp = (newer:AD)-[:SUPERSEDES|RESCINDS*1..12]->(ad)
           WHERE newer.number <> ad.number AND all(x IN nodes(sp) WHERE x.effective <= date($asOf))
           WITH ad, score, collect(DISTINCT newer.number) AS replaced_by
           RETURN ad.number AS ad_number, ad.title AS title, ad.effective_str AS effective,
                  score, replaced_by, size(replaced_by) > 0 AS is_superseded`,
          { qvec: qVec, asOf }
        ).rows;
      } catch (_) {
        vecRows = [];
      }
    }
    const fused = new Map();
    bm25Rows.forEach((r, idx) => {
      const item = fused.get(r.ad_number) || { ...r, rrf: 0 };
      item.rrf += 1.0 / (60 + idx + 1);
      fused.set(r.ad_number, item);
    });
    vecRows.forEach((r, idx) => {
      const item = fused.get(r.ad_number) || { ...r, rrf: 0 };
      item.rrf += 1.0 / (60 + idx + 1);
      fused.set(r.ad_number, item);
    });
    const ftRows = [...fused.values()]
      .sort((a, b) => b.rrf - a.rrf)
      .slice(0, 10)
      .map(r => ({ ...r, score: Number((vecRows.length ? r.rrf : r.score).toFixed(4)) }));
    const easaFt = runCypher(
      `CALL db.index.fulltext.queryNodes('easa_text_ft', $q) YIELD node, score
       RETURN node.ad_number AS ad_number, coalesce(node.agency, 'EASA') AS agency, node.kind AS kind, node.effective_str AS effective,
              node.subject AS subject, node.source_url AS source_url, score
       ORDER BY score DESC LIMIT 5`,
      { q: ftClean }
    ).rows;
    fulltextResult = {
      query: ftClean,
      searchMode: vecRows.length ? 'Hybrid Vector + BM25 RRF' : 'Fulltext BM25',
      active_hits: ftRows.filter(r => !r.is_superseded),
      superseded_traps_filtered: ftRows.filter(r => r.is_superseded),
      easa_hits: easaFt,
    };
  }

  const wasmMs = +(performance.now() - t0).toFixed(1);
  return {
    wasmMs,
    bootMs,
    resolvedModel: model,
    resolvedEngines,
    cypher: activeCypher,
    rows,
    easaHits,
    telemetry,
    fulltextResult,
  };
}

self.onmessage = async (ev) => {
  const msg = ev.data || {};
  try {
    if (msg.type === 'init') {
      const info = await bootGraph(msg.seed || {});
      self.postMessage({ type: 'ready', ...info });
    } else if (msg.type === 'query') {
      const res = queryGraph(msg.payload || {});
      self.postMessage({ type: 'result', id: msg.id, ...res });
    } else if (msg.type === 'batch_query') {
      const fleet = Array.isArray(msg.payload?.fleet) ? msg.payload.fleet : [];
      const defaultAsOf = msg.payload?.asOf || '2026-11-28';
      const t0 = performance.now();
      const items = fleet.map((row, idx) => {
        const asOf = row.asOf || defaultAsOf;
        const graphOut = queryGraph({
          aircraft: row.aircraft || '',
          model: row.model || '',
          part: row.part || '',
          adNumber: row.adNumber || '',
          asOf,
        });
        return {
          tail: row.tail || `ROW-${idx + 1}`,
          aircraft: row.aircraft || '',
          model: row.model || '',
          part: row.part || '',
          serial: row.serial || '',
          shippedAt: row.shippedAt || '',
          installedAt: row.installedAt || '',
          adNumber: row.adNumber || '',
          asOf,
          ...graphOut,
        };
      });
      self.postMessage({
        type: 'batch_result',
        id: msg.id,
        wasmMs: +(performance.now() - t0).toFixed(1),
        items,
      });
    }
  } catch (err) {
    self.postMessage({ type: 'error', id: msg.id, error: err ? err.message : String(err) });
  }
};
