import { Layers, Trophy } from 'lucide-react'
import { api } from '../api'
import { Banner, Spinner, useAsync } from './ui'

/**
 * What keeps recurring across every competitor teardown of this brand. The
 * server counts; this only shows. A move several competitors use on their own
 * is the market's evidence that it works.
 */
export default function PatternLibrary({ brand, refreshKey }) {
  const { data, loading, error } = useAsync(() => api.competitorPatterns(brand.id), [brand.id, refreshKey])

  if (loading && !data) return <div className="card p-5"><Spinner /></div>
  if (error) return <Banner kind="error">{error}</Banner>
  if (!data) return null

  return (
    <section className="card p-5 space-y-4">
      <header className="flex flex-wrap items-center gap-2">
        <Layers className="w-4 h-4 text-brand-400" />
        <h2 className="text-sm font-semibold text-white flex-1">مكتبة الأنماط الرابحة عند المنافسين</h2>
        {data.videos > 0 && (
          <span className="chip">{data.videos} فيديو · {data.competitors.length} منافس</span>
        )}
      </header>

      {data.videos === 0 ? (
        <p className="text-xs text-slate-500">
          حلّل أول فيديو منافس، والعناصر اللي نجّحته هتتجمع هنا. ومع كل فيديو جديد هتشوف إيه اللي بيتكرر في السوق
          وإيه اللي ينفع ينتقل لفيديوهاتك.
        </p>
      ) : (
        <>
          {data.competitors.length > 1 && (
            <div className="flex flex-wrap gap-1.5 text-[11px]">
              {data.competitors.map((c) => <span key={c.name} className="chip">{c.name} · {c.videos}</span>)}
            </div>
          )}

          {data.categories.length === 0 ? (
            <p className="text-xs text-slate-500">التحليلات اللي اتعملت مفيهاش عناصر متصنّفة لسه.</p>
          ) : (
            <div className="space-y-2">
              {data.categories.map((c) => (
                <details key={c.category} className="rounded-xl border border-ink-line">
                  <summary className="cursor-pointer px-3 py-2.5 flex flex-wrap items-center gap-x-3 gap-y-1">
                    <span className="text-sm text-white min-w-[140px]">{c.category}</span>
                    <span className="text-[11px] text-slate-400">
                      في {c.videos} من {data.videos} فيديو{c.competitors > 1 ? ` · ${c.competitors} منافسين` : ''}
                    </span>
                    {c.avg_strength != null && <Strength value={c.avg_strength} />}
                    {c.transferable > 0 && (
                      <span className="chip !text-emerald-300 !border-emerald-500/30 text-[11px]">
                        ينفع ينتقل: {c.transferable}
                      </span>
                    )}
                  </summary>
                  <ul className="border-t border-ink-line divide-y divide-ink-line">
                    {c.examples.map((e, i) => (
                      <li key={`${e.run_id}-${i}`} className="px-3 py-2 text-xs space-y-0.5">
                        <p className="flex flex-wrap items-center gap-2">
                          <span className="text-slate-200 font-medium">{e.name}</span>
                          {e.timestamp && <span className="text-slate-500 font-mono">{e.timestamp}</span>}
                          {e.strength != null && <span className="text-brand-300">{e.strength}/10</span>}
                          {e.transferable && <span className="chip text-[10px] !py-0">{e.transferable}</span>}
                        </p>
                        {e.why && <p className="text-slate-400">{e.why}</p>}
                        <p className="text-slate-600">{e.competitor} · {e.title}</p>
                      </li>
                    ))}
                  </ul>
                </details>
              ))}
            </div>
          )}

          {data.formulas.length > 0 && (
            <details className="rounded-xl border border-ink-line">
              <summary className="cursor-pointer px-3 py-2.5 text-sm text-white flex items-center gap-2">
                <Trophy className="w-4 h-4 text-amber-300" /> الفورمولا الرابحة لكل فيديو
              </summary>
              <ul className="border-t border-ink-line divide-y divide-ink-line">
                {data.formulas.map((f) => (
                  <li key={f.run_id} className="px-3 py-2 text-xs space-y-0.5">
                    <p className="text-slate-200">{f.formula}</p>
                    <p className="text-slate-500">
                      {f.competitor}{f.total != null ? ` · ${f.total}/100` : ''}{f.approved ? ' · معتمد' : ''}
                    </p>
                  </li>
                ))}
              </ul>
            </details>
          )}

          <p className="text-[11px] text-slate-600">
            اعتمد التحليل اللي عجبك، وبعدين اختاره «كمرجع» في UGC Scripts أو Video Ad Script عشان السكريبتات الجاية تتبني عليه.
          </p>
        </>
      )}
    </section>
  )
}

function Strength({ value }) {
  return (
    <span className="flex items-center gap-1.5 text-[11px] text-slate-400" title="متوسط القوة">
      <span className="w-16 h-1.5 rounded-full bg-ink-line overflow-hidden">
        <span className="block h-full bg-brand-500" style={{ width: `${value * 10}%` }} />
      </span>
      {value}/10
    </span>
  )
}
