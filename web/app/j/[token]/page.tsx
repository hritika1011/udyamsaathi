// "My Journey": her roadmap as a page (plan §6.11). Server component: it fetches the
// backend's /api/journey/{token}. All text comes from the API (`ui`, titles, summaries),
// so the translations and the legal facts stay in the backend.

import { notFound } from "next/navigation";
import {
  chatLink,
  formatDate,
  getJourney,
  whatsappLink,
  type Journey,
  type Lang,
  type Stage,
  type Task,
} from "@/lib/journey";
import SpeakButton from "./SpeakButton";

export const dynamic = "force-dynamic";

const TASK_STYLE: Record<Task["status"], { dot: string; badge: string; icon: string }> = {
  done: { dot: "bg-emerald-600 text-white", badge: "bg-emerald-100 text-emerald-900", icon: "✓" },
  in_progress: { dot: "bg-amber-500 text-white", badge: "bg-amber-100 text-amber-900", icon: "…" },
  todo: { dot: "bg-white text-slate-700 border-2 border-slate-400", badge: "bg-slate-100 text-slate-800", icon: "" },
  skipped: { dot: "bg-slate-200 text-slate-500", badge: "bg-slate-100 text-slate-500", icon: "–" },
};

const STAGE_STYLE: Record<Stage["status"], string> = {
  done: "bg-[#ffb81c] text-[#083d32] border-[#ffb81c]",
  in_progress: "text-white border-[#ffb81c]",
  todo: "text-white border-[#7fae9f]",
  empty: "text-white/50 border-white/20",
};

export default async function JourneyPage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  const j = await getJourney(token);
  if (!j) notFound();
  const chat = chatLink();
  const talk = chat || whatsappLink();

  return (
    <div lang={j.language} className="lg:grid lg:min-h-screen lg:grid-cols-[360px_1fr]">
      <div className="bg-[#083d32] text-white">
        <div className="mx-auto max-w-3xl px-5 py-7 lg:sticky lg:top-0 lg:px-7">
          <Header j={j} />
          {j.ready && <Stepper stages={j.stages} />}
          {talk && (
            <a
              href={talk}
              className="mt-6 flex min-h-13 items-center justify-center rounded-2xl bg-[#ffb81c] px-6 text-lg font-semibold text-[#083d32] hover:bg-[#ffc84d]"
            >
              {chat ? j.ui.chat : j.ui.continue}
            </a>
          )}
        </div>
      </div>
      <main className="mx-auto w-full max-w-3xl space-y-8 px-4 py-7 lg:px-8">
        {!j.ready ? (
          <p className="rounded-2xl bg-white p-5 text-lg shadow-sm">{j.ui.not_ready}</p>
        ) : (
          <>
            {j.next_reminder && (
              <p className="rounded-2xl border-2 border-amber-400 bg-amber-50 p-4 text-base">
                <span className="font-semibold">⏰ {j.ui.reminder}:</span> {j.next_reminder.title} ·{" "}
                {formatDate(j.next_reminder.due_date, j.language)}
              </p>
            )}
            {j.stages.map((stage, i) => (
              <StageSection key={stage.key} stage={stage} index={i} j={j} />
            ))}
            <p className="text-sm text-slate-600">{j.ui.you_submit}</p>
          </>
        )}
        <Documents j={j} />
      </main>
    </div>
  );
}

function Header({ j }: { j: Journey }) {
  const who = [j.business_name || j.name, j.product].filter(Boolean).join(" · ");
  return (
    <header>
      <p className="text-base text-[#bcd8cf]">UdyamSaathi</p>
      <h1 className="mt-1 text-3xl font-bold leading-tight">{j.ui.title}</h1>
      {who && <p className="mt-2 text-lg">{who}</p>}
      {j.location && <p className="text-base opacity-90">📍 {j.location}</p>}
      {j.ready && (
        <div className="mt-4">
          <div className="flex items-baseline justify-between text-base">
            <span>{j.progress.percent === 100 ? j.ui.all_done : j.ui.progress}</span>
            <span className="text-2xl font-bold">{j.progress_pct}%</span>
          </div>
          <div
            className="mt-2 h-3 w-full overflow-hidden rounded-full bg-white/15"
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={j.progress_pct}
            aria-label={j.ui.progress}
          >
            <div className="h-full rounded-full bg-[#ffb81c]" style={{ width: `${j.progress_pct}%` }} />
          </div>
        </div>
      )}
    </header>
  );
}

function Stepper({ stages }: { stages: Stage[] }) {
  return (
    <ol className="mt-6 grid grid-cols-4 gap-1">
      {stages.map((s, i) => (
        <li key={s.key}>
          <a href={`#stage-${s.key}`} className="flex flex-col items-center gap-1 text-center">
            <span
              className={`flex h-11 w-11 items-center justify-center rounded-full border-2 text-lg font-bold ${STAGE_STYLE[s.status]}`}
            >
              {s.status === "done" ? "✓" : i + 1}
            </span>
            <span className="text-sm font-medium leading-tight">{s.title}</span>
          </a>
        </li>
      ))}
    </ol>
  );
}

function StageSection({ stage, index, j }: { stage: Stage; index: number; j: Journey }) {
  return (
    <section id={`stage-${stage.key}`} className="scroll-mt-4">
      <h2 className="mb-2 text-xl font-bold text-[#0d5c4a]">
        {index + 1}. {stage.title}
      </h2>
      {stage.tasks.length === 0 ? (
        <p className="rounded-2xl bg-white/60 p-4 text-slate-500">{j.ui.no_steps}</p>
      ) : (
        <ul className="space-y-3">
          {stage.tasks.map((task) => (
            <li key={task.rule_id}>
              <TaskCard task={task} j={j} isNext={task.rule_id === j.next_step} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function speechText(task: Task, j: Journey): string {
  const parts = [task.title, task.status_label, task.summary || ""];
  if (task.docs_needed.length) parts.push(`${j.ui.docs}: ${task.docs_needed.join(", ")}`);
  return parts.filter(Boolean).join(". ");
}

function TaskCard({ task, j, isNext }: { task: Task; j: Journey; isNext: boolean }) {
  const style = TASK_STYLE[task.status];
  const lang: Lang = j.language;
  return (
    <div
      className={`relative rounded-2xl bg-white shadow-sm ${
        isNext ? "ring-3 ring-[#ffb81c]" : ""
      } ${task.status === "skipped" ? "opacity-70" : ""}`}
    >
      <div className="absolute right-3 top-3 z-10">
        <SpeakButton text={speechText(task, j)} lang={lang} label={j.ui.listen} noVoice={j.ui.no_voice} />
      </div>
      <details open={isNext}>
        <summary className="flex min-h-16 cursor-pointer items-start gap-3 p-4 pr-20">
          <span
            className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-base font-bold ${style.dot}`}
            aria-hidden
          >
            {style.icon}
          </span>
          <span className="flex-1">
            {isNext && (
              <span className="block text-sm font-semibold text-amber-800">
                {j.ui.next}
              </span>
            )}
            <span className={`block text-lg font-semibold leading-snug ${task.status === "skipped" ? "line-through" : ""}`}>
              {task.title}
            </span>
            <span className="mt-1 flex flex-wrap items-center gap-2">
              <span className={`rounded-full px-2 py-0.5 text-sm ${style.badge}`}>{task.status_label}</span>
              {task.due_date && task.status !== "done" && (
                <span className="text-sm text-slate-600">
                  {j.ui.due} {formatDate(task.due_date, lang)}
                </span>
              )}
              <span className="chevron text-slate-500 transition-transform" aria-hidden>
                ▾
              </span>
            </span>
          </span>
        </summary>
        <div className="space-y-3 border-t border-slate-100 px-4 pb-4 pt-3 text-base">
          {task.kind && (
            <p className="text-sm font-medium text-slate-600">
              {task.kind === "legal" ? `⚖️ ${j.ui.legal}` : `💡 ${j.ui.practice}`}
            </p>
          )}
          {task.summary && <p className="leading-relaxed">{task.summary}</p>}
          {task.docs_needed.length > 0 && (
            <div>
              <p className="font-semibold">📂 {j.ui.docs}</p>
              <ul className="ml-6 list-disc">
                {task.docs_needed.map((d) => (
                  <li key={d}>{d}</li>
                ))}
              </ul>
            </div>
          )}
          {!task.verified && (
            <p className="rounded-xl bg-amber-50 p-3 text-sm text-amber-900">{j.ui.unverified}</p>
          )}
          <div className="flex flex-col gap-2">
            {task.portal_url && (
              <a
                href={task.portal_url}
                target="_blank"
                rel="noopener noreferrer"
                className="flex min-h-12 items-center justify-center rounded-xl bg-[#0d5c4a] px-4 text-center font-semibold text-white"
              >
                🌐 {j.ui.portal}
              </a>
            )}
            {task.datasheet_url && (
              <a
                href={task.datasheet_url}
                target="_blank"
                rel="noopener noreferrer"
                className="flex min-h-12 items-center justify-center rounded-xl border-2 border-[#0d5c4a] px-4 text-center font-semibold text-[#0d5c4a]"
              >
                📄 {j.ui.datasheet}
              </a>
            )}
          </div>
          {task.source_url && (
            <p className="text-sm text-slate-600">
              {j.ui.source}:{" "}
              <a href={task.source_url} target="_blank" rel="noopener noreferrer" className="underline">
                {task.source_title || task.source_url}
              </a>
            </p>
          )}
        </div>
      </details>
    </div>
  );
}

function Documents({ j }: { j: Journey }) {
  return (
    <section>
      <h2 className="mb-2 text-xl font-bold text-[#0d5c4a]">{j.ui.documents}</h2>
      {j.documents.length === 0 ? (
        <p className="rounded-2xl bg-white/60 p-4 text-slate-600">{j.ui.no_documents}</p>
      ) : (
        <ul className="space-y-2">
          {j.documents.map((d) => (
            <li key={d.url}>
              <a
                href={d.url}
                target="_blank"
                rel="noopener noreferrer"
                className="flex min-h-14 items-center gap-3 rounded-2xl bg-white p-4 shadow-sm"
              >
                <span className="text-2xl" aria-hidden>
                  {d.kind.endsWith("png") ? "🖼️" : d.kind === "listing" ? "🛒" : "📄"}
                </span>
                <span className="flex-1">
                  <span className="block font-semibold">{d.title || d.kind}</span>
                  {d.created_at && (
                    <span className="block text-sm text-slate-600">{formatDate(d.created_at, j.language)}</span>
                  )}
                </span>
              </a>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
