import init, { RelateDb } from './vendor/relate-wasm/relate.js';

let db = null;
let bootMs = 0;

function sanitizeLucene(raw) {
  return (String(raw || '').match(/[A-Za-z0-9]+/g) || []).join(' ');
}

function normalizeModel(raw) {
  let s = String(raw || '').trim().replace(/\s+/g, ' ').replace(/\*+$/, '');
  if (!s) return '';
  s = s.replace(/^(?:Avco|Textron)\s+Lycoming\b/i, 'Lycoming');
  s = s.replace(/^LYC\b/i, 'Lycoming');
  s = s.replace(/^Teledyne\s+Continental(?:\s+Motors)?\b/i, 'Continental');
  s = s.replace(/^Continental\s+(?:Motors|Aerospace(?:\s+Technologies)?)\b/i, 'Continental');
  s = s.replace(/^(?:CONT|TCM|TELED)\b/i, 'Continental');
  s = s.replace(/^(?:Bombardier|BRP)[-\s]*(?:Rotax|Powertrain)\b/i, 'Rotax');
  s = s.replace(/^Rotax\s+ROTAX/i, 'Rotax ');
  s = s.replace(/^(?:Thielert|THIELT|Technify(?:\s+Motors)?)\b/i, 'Continental');
  s = s.replace(/^AUSTRO\b(?!\s+Engine\b)/i, 'Austro Engine');
  s = s.replace(/^HARTZL\b/i, 'Hartzell');
  s = s.replace(/^MCAULY\b/i, 'McCauley');
  s = s.replace(/^SNSNCH\b/i, 'Sensenich');
  s = s.replace(/\s+SERIES$/i, '');
  s = s.replace(/\b0-(\d{3,4})\b/g, 'O-$1');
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

const MODEL_EXPR =
  "(toLower(m.name) = toLower($model) " +
  "OR toLower(m.name) ENDS WITH (' ' + toLower($model)) " +
  "OR toLower(m.name) STARTS WITH (toLower($model) + '-') " +
  "OR toLower(m.name) CONTAINS (' ' + toLower($model) + '-') " +
  "OR toLower($model) STARTS WITH (toLower(m.name) + '-') " +
  "OR (toLower(m.name) STARTS WITH 'rotax 91' " +
  "AND (toLower(m.name) ENDS WITH '2a' OR toLower(m.name) ENDS WITH '2f' OR toLower(m.name) ENDS WITH '2s' OR toLower(m.name) ENDS WITH '4f') " +
  "AND toLower($model) IN [toLower(m.name) + '1', toLower(m.name) + '2', toLower(m.name) + '3', toLower(m.name) + '4']))";

async function bootGraph(seed) {
  const t0 = performance.now();
  await init();
  db = new RelateDb();
  db.begin();
  runCypher(
    `UNWIND $ads AS a
     MERGE (ad:AD {number: a.number})
     SET ad.title = a.title,
         ad.summary = a.summary,
         ad.effective = date(a.effective),
         ad.effective_str = a.effective,
         ad.in_corpus = coalesce(a.in_corpus, true),
         ad.source_url = a.source_url,
         ad.manufacturer = a.manufacturer,
         ad.sdr_count = coalesce(a.sdr_count, 0),
         ad.sdr_sample = coalesce(a.sdr_sample, ''),
         ad.compliance_interval = a.compliance_interval,
         ad.terminating_action = coalesce(a.terminating_action, false),
         ad.missing_field_hint = a.missing_field_hint`,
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
     FOREACH (_ IN CASE WHEN s.rel <> 'RESCINDS' THEN [1] ELSE [] END |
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
     MERGE (d:AuthorityDirective {ad_number: e.ad_number})
     SET d.kind = e.kind,
         d.effective_str = e.effective,
         d.subject = e.subject,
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
         m.cadors_count = coalesce(s.cadors_count, 0)`,
    { ms: seed.model_signals || [] }
  );
  runCypher(
    `CREATE FULLTEXT INDEX ad_text_ft IF NOT EXISTS FOR (a:AD) ON EACH [a.number, a.title, a.summary, a.manufacturer]`
  );
  runCypher(
    `CREATE FULLTEXT INDEX easa_text_ft IF NOT EXISTS FOR (d:AuthorityDirective) ON EACH [d.ad_number, d.subject]`
  );
  db.commit();
  bootMs = +(performance.now() - t0).toFixed(1);
  const counts = runCypher(
    `MATCH (a:AD) WITH count(a) AS ads
     MATCH (e:AuthorityDirective) WITH ads, count(e) AS easa
     MATCH (ac:AircraftType) WITH ads, easa, count(ac) AS aircraft
     RETURN ads, easa, aircraft`
  ).rows[0] || {};
  return { bootMs, counts };
}

function queryGraph(payload) {
  const t0 = performance.now();
  const asOf = payload.asOf || '2026-11-28';
  const part = (payload.part || '').trim().toUpperCase();
  const aircraft = (payload.aircraft || '').trim();
  let model = normalizeModel(payload.model || '');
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
    if (acRows.length) {
      model = acRows[0].engine_model;
    }
  }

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
    "ORDER BY effective DESC, ad_number DESC LIMIT 25";

  let rows = [];
  if (model || part) {
    rows = runCypher(complianceCypher, { asOf, model, part }).rows;
  }

  const activeAds = [...new Set(rows.map(r => r.ad_number).filter(Boolean))];
  let easaHits = [];
  if (model) {
    easaHits = runCypher(
      `MATCH (e:AuthorityDirective)-[:APPLIES_TO]->(m:EngineModel)
       WHERE ${MODEL_EXPR}
       RETURN DISTINCT e.ad_number AS ad_number, e.kind AS kind, e.effective_str AS effective,
              e.subject AS subject, e.source_url AS source_url, e.mirrors_faa AS mirrors_faa
       ORDER BY effective DESC LIMIT 8`,
      { model }
    ).rows;
  } else if (activeAds.length) {
    easaHits = runCypher(
      `MATCH (e:AuthorityDirective)-[:MIRRORS]->(a:AD)
       WHERE a.number IN $ads
       RETURN DISTINCT e.ad_number AS ad_number, e.kind AS kind, e.effective_str AS effective,
              e.subject AS subject, e.source_url AS source_url, e.mirrors_faa AS mirrors_faa
       ORDER BY effective DESC LIMIT 8`,
      { ads: activeAds }
    ).rows;
  }

  let telemetry = { model_sdr_count: 0, model_cadors_count: 0, part_sdr_count: 0 };
  if (model) {
    const mr = runCypher(
      `MATCH (m:EngineModel) WHERE ${MODEL_EXPR}
       RETURN sum(coalesce(m.sdr_count, 0)) AS sdr_count, sum(coalesce(m.cadors_count, 0)) AS cadors_count`,
      { model }
    ).rows[0];
    if (mr) {
      telemetry.model_sdr_count = Number(mr.sdr_count || 0);
      telemetry.model_cadors_count = Number(mr.cadors_count || 0);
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
  const ftClean = sanitizeLucene(payload.fulltext || '');
  if (ftClean) {
    const ftRows = runCypher(
      `CALL db.index.fulltext.queryNodes('ad_text_ft', $q) YIELD node, score
       WITH node AS ad, score
       WHERE coalesce(ad.in_corpus, true) = true AND ad.effective <= date($asOf)
       OPTIONAL MATCH sp = (newer:AD)-[:SUPERSEDES|RESCINDS*1..6]->(ad)
       WHERE all(x IN nodes(sp) WHERE x.effective <= date($asOf))
       WITH ad, score, collect(DISTINCT newer.number) AS replaced_by
       RETURN ad.number AS ad_number, ad.title AS title, ad.effective_str AS effective,
              score, replaced_by, size(replaced_by) > 0 AS is_superseded
       ORDER BY score DESC LIMIT 10`,
      { q: ftClean, asOf }
    ).rows;
    const easaFt = runCypher(
      `CALL db.index.fulltext.queryNodes('easa_text_ft', $q) YIELD node, score
       RETURN node.ad_number AS ad_number, node.kind AS kind, node.effective_str AS effective,
              node.subject AS subject, node.source_url AS source_url, score
       ORDER BY score DESC LIMIT 5`,
      { q: ftClean }
    ).rows;
    fulltextResult = {
      query: ftClean,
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
    cypher: complianceCypher,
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
    }
  } catch (err) {
    self.postMessage({ type: 'error', id: msg.id, error: err ? err.message : String(err) });
  }
};
