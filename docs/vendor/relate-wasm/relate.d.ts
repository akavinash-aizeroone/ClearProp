/* tslint:disable */
/* eslint-disable */

/**
 * Opaque handle to a Relate database with one connection.
 *
 * `new` is in-memory. [`RelateDb::open`] is an OPFS database (ADR-0145).
 */
export class RelateDb {
    free(): void;
    [Symbol.dispose](): void;
    /**
     * Start an explicit transaction (ADR-0028, ADR-0775). Every
     * `execute` / `executeScript` statement until the end runs inside
     * it on the handle's one connection: reads see the pinned snapshot
     * plus the transaction's own writes, per-statement stats are
     * unchanged, and nothing is durable until [`Self::commit`]. Nested
     * `begin` throws `already in a transaction`. `BEGIN` as Cypher is
     * a parse error (ADR-0028 §8) — this method is the surface.
     */
    begin(): void;
    /**
     * Classify one statement without executing it (`relate::classify_wire`,
     * ADR-0773): the wire envelope of the statement **as sent** — no
     * columns or rows, the structured plan and the plan-time
     * notifications, plus `queryType`, the plan-derived classification
     * the envelope carries only here. A caller-typed `PROFILE`
     * classifies as the statement it wraps and never runs; a syntax
     * error echoes the caller's own statement, caret included, exactly
     * as `execute` reports it.
     */
    classify(query: string, params_json?: string | null): string;
    /**
     * Durably commit the explicit transaction and return its bookmark
     * (ADR-0502 §7): the engine's commit sequence spelled `relate:<n>`
     * (ADR-0310), monotonic per store — or `undefined` when the
     * transaction committed nothing (it wrote nothing): no bookmark is
     * fabricated for a commit that crossed no WAL boundary. Throws `no
     * transaction` when none is open, and `transaction failed; rollback
     * required` when a statement error failed it.
     */
    commit(): string | undefined;
    /**
     * Run a script of one or more statements (`relate::run_script_wire`,
     * ADR-0131): one envelope per statement run, stopping after the first
     * error; none for a blank or comment-only script.
     */
    executeScript(script: string, params_json?: string | null): string[];
    /**
     * Run one statement (`relate::execute_wire_with_options`, ADR-0816):
     * its wire envelope. `options` is an optional object; `{ readOnly:
     * true }` runs this statement under the read access mode on a
     * writable handle — a statement that would write is refused as an
     * `error` in the envelope with no stats, and the handle's mode is
     * unchanged afterwards. An unknown key or wrong type is an `error`
     * envelope too, and the statement does not run.
     */
    execute(query: string, params_json?: string | null, options?: any | null): string;
    /**
     * `readOnly` loads once and refuses writes (ADR-0136). Omit it, or pass
     * false, to keep the writable open. `new RelateDb()` stays writable.
     * `preview` is the typed preview opt-in (ADR-0719) — a comma-separated
     * feature-name list, the same grammar as the CLI's `--preview`; the
     * only opt-in source a wasm host has, unioned at the open with the
     * store's own `relate.yaml`. A bad name fails the construction.
     * `options` is a plain object of the engine knobs that are environment
     * variables elsewhere (`maxTraversalDepth`, `expressionMemoryLimit`,
     * `expressionMemoBudget`, `logicalGraphSizeLimit`,
     * `concurrentLogicalWorkspaceLimit`, `safeMode`); an unknown key or a
     * value the engine refuses fails the construction.
     */
    constructor(read_only?: boolean | null, preview?: string | null, options?: any | null);
    /**
     * Open `opfs://<name>` in a dedicated worker (ADR-0145).
     *
     * `<name>` is one segment of 1–64 characters from `[A-Za-z0-9_-]`.
     * On the page thread this rejects before touching OPFS. `readOnly`
     * loads once and refuses writes (ADR-0136); omit it to stay writable.
     * `preview` is the typed preview opt-in (ADR-0719) — the same grammar
     * as the constructor's, the only opt-in source a wasm host has,
     * unioned at the open with the store's own `relate.yaml`. `options` is
     * the constructor's engine-knob object.
     */
    static open(uri: string, read_only?: boolean | null, preview?: string | null, options?: any | null): Promise<RelateDb>;
    /**
     * Reset to a fresh, empty store of the same backing, keeping the
     * handle's own open request (ADR-0719: a reset never silently
     * narrows the dialect). One dispatch on the typed backing: a parked
     * failed reset and a handle opened read-only both refuse.
     */
    reset(): void;
    /**
     * Discard the explicit transaction's writes (ADR-0028): nothing is
     * appended. Throws `no transaction` when none is open. Connection
     * drop — including [`Self::reset`] — is the implicit rollback, so
     * an open transaction is never checkpointed.
     */
    rollback(): void;
    /**
     * Bound each following statement to `ms` milliseconds (ADR-0815): past
     * it the statement ends with the `TimedOut` envelope and the database
     * stays usable. `0` or `undefined` clears the bound. The deadline is
     * checked as the executor works, so a statement ends at its next poll,
     * not mid-instruction.
     */
    setStatementTimeout(ms?: number | null): void;
}

export function __start(): void;

/**
 * Render a script's envelopes (JSON strings, as `executeScript` returns
 * them) as a recording (ADR-0131, ADR-0132): JSON `{kind, text, table,
 * graph, stats}` from `relate_formatter::recording`. Throws on an envelope
 * that is not wire JSON.
 */
export function renderResult(envelopes: string[]): string;

export type InitInput = RequestInfo | URL | Response | BufferSource | WebAssembly.Module;

export interface InitOutput {
    readonly memory: WebAssembly.Memory;
    readonly __start: () => void;
    readonly __wbg_relatedb_free: (a: number, b: number) => void;
    readonly relatedb_begin: (a: number) => [number, number];
    readonly relatedb_classify: (a: number, b: number, c: number, d: number, e: number) => [number, number];
    readonly relatedb_commit: (a: number) => [number, number, number, number];
    readonly relatedb_execute: (a: number, b: number, c: number, d: number, e: number, f: number) => [number, number];
    readonly relatedb_executeScript: (a: number, b: number, c: number, d: number, e: number) => [number, number];
    readonly relatedb_new: (a: number, b: number, c: number, d: number) => [number, number, number];
    readonly relatedb_open: (a: number, b: number, c: number, d: number, e: number, f: number) => any;
    readonly relatedb_reset: (a: number) => [number, number];
    readonly relatedb_rollback: (a: number) => [number, number];
    readonly relatedb_setStatementTimeout: (a: number, b: number, c: number) => [number, number];
    readonly renderResult: (a: number, b: number) => [number, number, number, number];
    readonly wasm_bindgen_19529f50b415a0bd___convert__closures_____invoke___js_sys_42412560341e9281___Function_fn_wasm_bindgen_19529f50b415a0bd___JsValue_____wasm_bindgen_19529f50b415a0bd___sys__Undefined___js_sys_42412560341e9281___Function_fn_wasm_bindgen_19529f50b415a0bd___JsValue_____wasm_bindgen_19529f50b415a0bd___sys__Undefined_______true_: (a: number, b: number, c: any, d: any) => void;
    readonly wasm_bindgen_19529f50b415a0bd___convert__closures_____invoke___wasm_bindgen_19529f50b415a0bd___JsValue__core_37ee0ce0c4cd57d5___result__Result_____wasm_bindgen_19529f50b415a0bd___JsError___true_: (a: number, b: number, c: any) => [number, number];
    readonly __wbindgen_malloc: (a: number, b: number) => number;
    readonly __wbindgen_realloc: (a: number, b: number, c: number, d: number) => number;
    readonly __wbindgen_free: (a: number, b: number, c: number) => void;
    readonly __wbindgen_exn_store: (a: number) => void;
    readonly __externref_table_alloc: () => number;
    readonly __wbindgen_externrefs: WebAssembly.Table;
    readonly __wbindgen_destroy_closure: (a: number, b: number) => void;
    readonly __externref_table_dealloc: (a: number) => void;
    readonly __externref_drop_slice: (a: number, b: number) => void;
    readonly __wbindgen_start: () => void;
}

export type SyncInitInput = BufferSource | WebAssembly.Module;

/**
 * Instantiates the given `module`, which can either be bytes or
 * a precompiled `WebAssembly.Module`.
 *
 * @param {{ module: SyncInitInput }} module - Passing `SyncInitInput` directly is deprecated.
 *
 * @returns {InitOutput}
 */
export function initSync(module: { module: SyncInitInput } | SyncInitInput): InitOutput;

/**
 * If `module_or_path` is {RequestInfo} or {URL}, makes a request and
 * for everything else, calls `WebAssembly.instantiate` directly.
 *
 * @param {{ module_or_path: InitInput | Promise<InitInput> }} module_or_path - Passing `InitInput` directly is deprecated.
 *
 * @returns {Promise<InitOutput>}
 */
export default function __wbg_init (module_or_path?: { module_or_path: InitInput | Promise<InitInput> } | InitInput | Promise<InitInput>): Promise<InitOutput>;
