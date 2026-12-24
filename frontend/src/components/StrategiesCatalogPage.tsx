import { useCallback, useEffect, useState } from "react";
import { BookOpenCheck, CheckCircle2, Code2, Cpu, Layers, ShieldAlert } from "lucide-react";

import type { QuantPulseApiClient } from "../api/client";
import { useQuantStore } from "../store/useQuantStore";
import type { CatalogIndicatorItem, CatalogStrategyItem } from "../types/api";

interface StrategiesCatalogPageProps {
  api: QuantPulseApiClient;
}

export function StrategiesCatalogPage({ api }: StrategiesCatalogPageProps) {
  const { strategyKey, setStrategyKey, setActiveScreen } = useQuantStore();
  const [strategies, setStrategies] = useState<CatalogStrategyItem[]>([]);
  const [indicators, setIndicators] = useState<CatalogIndicatorItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showCodeCols, setShowCodeCols] = useState(false);

  const loadCatalog = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [sRes, iRes] = await Promise.all([
        api.fetchCatalogStrategies(),
        api.fetchCatalogIndicators(),
      ]);
      setStrategies(sRes.strategies);
      setIndicators(iRes.indicators);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load dynamic catalog.");
    } finally {
      setLoading(false);
    }
  }, [api]);

  useEffect(() => {
    void loadCatalog();
  }, [loadCatalog]);

  return (
    <div className="space-y-4" data-testid="screen-strategies">
      <div className="bento-card flex flex-wrap items-center justify-between gap-3 px-4 py-3">
        <div className="flex items-center gap-2.5">
          <BookOpenCheck className="h-5 w-5 text-cyan-400" />
          <div>
            <h1 className="text-sm font-semibold text-white">
              QuantPulse White-Box Strategies &amp; Indicators Catalog (fx)
            </h1>
            <p className="text-xs text-slate-400">
              Live documentation introspected directly from backend Python strategy &amp; indicator
              modules — zero black-box rules.
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={() => setActiveScreen("screener")}
          className="rounded-md border border-[#2a3142] bg-[#161f30] px-3 py-1.5 text-xs font-medium text-cyan-300 hover:border-cyan-400"
        >
          Apply in F&amp;O Screener →
        </button>
      </div>

      {loading ? (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {[1, 2, 3, 4].map((idx) => (
            <div
              key={idx}
              className="bento-card h-44 animate-pulse bg-[#111827]/70 border-[#1e2430]"
            />
          ))}
        </div>
      ) : error ? (
        <div className="bento-card flex items-center justify-between border-rose-500/40 bg-rose-950/20 px-4 py-3 text-xs text-rose-200">
          <span className="inline-flex items-center gap-2">
            <ShieldAlert className="h-4 w-4 text-rose-400" />
            {error}
          </span>
          <button
            type="button"
            onClick={() => void loadCatalog()}
            className="rounded border border-rose-400/40 px-2.5 py-1 text-rose-100 hover:bg-rose-500/20"
          >
            Retry
          </button>
        </div>
      ) : (
        <>
          <section className="space-y-3">
            <h2 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
              <Layers className="h-4 w-4 text-cyan-400" />
              Implemented Strategies ({strategies.length})
            </h2>
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
              {strategies.map((st) => {
                const isActive = st.key === strategyKey;
                return (
                  <article
                    key={st.key}
                    className={`bento-card p-4 space-y-3 ${
                      isActive ? "border-cyan-500/60" : "border-[#1e2430]"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="flex items-center gap-2">
                          <h3 className="text-sm font-semibold text-white">{st.name}</h3>
                          <span className="rounded bg-[#161f30] px-1.5 py-0.5 text-[10px] tabular-mono text-slate-300">
                            {st.key}
                          </span>
                          {st.badge && (
                            <span
                              className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                                st.key === "adx_3atr_swing"
                                  ? "bg-amber-500/15 text-amber-300"
                                  : st.key === "range_retest"
                                    ? "bg-purple-500/15 text-purple-300"
                                    : "bg-cyan-500/15 text-cyan-300"
                              }`}
                            >
                              {st.badge}
                            </span>
                          )}
                          {st.eod_compatible && (
                            <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300">
                              EOD-Safe
                            </span>
                          )}
                        </div>
                        <p className="mt-1 text-xs text-slate-400">{st.description}</p>
                      </div>
                      <button
                        type="button"
                        onClick={() => {
                          setStrategyKey(st.key);
                          setActiveScreen("screener");
                        }}
                        className={`shrink-0 rounded-md px-2.5 py-1 text-xs font-semibold ${
                          isActive
                            ? "bg-cyan-500 text-slate-950"
                            : "border border-[#2a3142] bg-[#161f30] text-slate-200 hover:border-cyan-400"
                        }`}
                      >
                        {isActive ? "Active Strategy" : "Activate & Scan"}
                      </button>
                    </div>

                    <div className="flex flex-wrap gap-1.5">
                      {st.supported_modes.map((m) => (
                        <span
                          key={m.id}
                          className="rounded border border-[#2a3142] bg-[#0b0f17] px-2 py-0.5 text-[10px] tabular-mono text-slate-300"
                        >
                          {m.summary}
                        </span>
                      ))}
                    </div>

                    <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2 text-[11px]">
                      <div className="rounded border border-[#1e2430] bg-[#0b0f17] p-2.5 space-y-1">
                        <div className="font-semibold text-emerald-300">Entry Checklist</div>
                        <ul className="space-y-1 text-slate-300 list-disc pl-3.5">
                          {st.entry_rules.map((r) => (
                            <li key={r}>{r}</li>
                          ))}
                        </ul>
                      </div>
                      <div className="rounded border border-[#1e2430] bg-[#0b0f17] p-2.5 space-y-2">
                        <div>
                          <div className="font-semibold text-rose-300">Stop Loss Rules</div>
                          <ul className="mt-1 space-y-1 text-slate-300 list-disc pl-3.5">
                            {st.stop_loss_rules.map((r) => (
                              <li key={r}>{r}</li>
                            ))}
                          </ul>
                        </div>
                        <div>
                          <div className="font-semibold text-cyan-300">Target &amp; Trail Rules</div>
                          <ul className="mt-1 space-y-1 text-slate-300 list-disc pl-3.5">
                            {st.target_rules.map((r) => (
                              <li key={r}>{r}</li>
                            ))}
                          </ul>
                        </div>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#1e2430] pt-2 text-[11px]">
                      <div className="flex flex-wrap gap-1">
                        <span className="text-slate-400">Indicators:</span>
                        {st.required_indicators.map((id) => (
                          <span
                            key={id}
                            className="rounded bg-[#161f30] px-1.5 py-0.5 tabular-mono text-[10px] text-cyan-200"
                          >
                            {id}
                          </span>
                        ))}
                      </div>
                      <span className="tabular-mono text-[10px] text-slate-400">
                        {Object.entries(st.default_params)
                          .map(([k, v]) => `${k}=${v}`)
                          .join(" · ")}
                      </span>
                    </div>
                  </article>
                );
              })}
            </div>
          </section>

          <section className="space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
                <Cpu className="h-4 w-4 text-amber-400" />
                Broker-Parity Indicators &amp; Math Registry ({indicators.length})
              </h2>
              <button
                type="button"
                data-testid="toggle-code-signatures-btn"
                onClick={() => setShowCodeCols((v) => !v)}
                className="inline-flex items-center gap-1 rounded border border-[#2a3142] bg-[#161f30] px-2 py-1 text-[11px] font-medium text-slate-300 hover:border-cyan-400 hover:text-white"
              >
                <Code2 className="h-3.5 w-3.5" />
                {showCodeCols ? "Hide </> Code" : "</> Code"}
              </button>
            </div>
            <div className="bento-card overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[#1e2430] bg-[#0b0f17] text-[11px] uppercase text-slate-400">
                  <tr>
                    <th className="px-3 py-2">Indicator</th>
                    <th className="px-3 py-2">Category</th>
                    <th className="px-3 py-2">Placement</th>
                    <th className="px-3 py-2">Formula / Broker Note</th>
                    {showCodeCols && <th className="px-3 py-2">Python Function</th>}
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#1e2430]">
                  {indicators.map((ind) => (
                    <tr key={ind.id} className="hover:bg-[#161f30]/50">
                      <td className="px-3 py-2 font-medium text-white whitespace-nowrap">
                        <span className="inline-flex items-center gap-1.5">
                          <span
                            className="inline-block h-2.5 w-2.5 rounded-full"
                            style={{ backgroundColor: ind.color }}
                          />
                          {ind.name}
                        </span>
                      </td>
                      <td className="px-3 py-2 text-slate-300">{ind.category}</td>
                      <td className="px-3 py-2">
                        <span className="rounded bg-[#161f30] px-1.5 py-0.5 text-[10px] uppercase text-slate-300">
                          {ind.placement}
                        </span>
                      </td>
                      <td className="px-3 py-2 text-slate-300">{ind.broker_formula_note}</td>
                      {showCodeCols && (
                        <td className="px-3 py-2 tabular-mono text-[11px] text-cyan-300">
                          <span className="inline-flex items-center gap-1">
                            <Code2 className="h-3 w-3 shrink-0 text-slate-500" />
                            {ind.python_signature}
                          </span>
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="flex items-center gap-2 text-[11px] text-slate-400">
              <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
              Wilder smoothing (`alpha = 1/N`) and closed-bar OBV reconciliation guarantee
              exact deterministic parity across Screener, Chart Inspector, and Backtest Lab.
            </div>
          </section>
        </>
      )}
    </div>
  );
}
