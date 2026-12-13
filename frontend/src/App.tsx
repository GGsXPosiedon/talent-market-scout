import { useMemo, useState, type FormEvent } from "react";
import ScatterList, { type ScatterItem } from "@/components/ui/scatter-list";
import { ColdEmailCrowdHero } from "@/components/ui/cold-email-crowd-hero";

type Insight = {
  finding: string;
  confidence: "High" | "Medium" | "Low";
  evidence_count: number;
  caveat?: string | null;
  source_posting_urls?: string[];
};

type MarketBrief = {
  role: string;
  location: string;
  summary: string;
  insights: Insight[];
  recommendations: {
    suggested_job_title: string;
    salary_band: string;
    top_skills_to_feature: string[];
  };
  hiring_outlook: "Favourable" | "Competitive" | "Hard to fill";
  outlook_reason: string;
  run_notes: string[];
};

type Clarification = { questions: string[]; why?: string };
type ScoutPayload = {
  thread_id: string;
  request_text?: string;
  brief?: MarketBrief | null;
  markdown?: string | null;
  pause?: Clarification | null;
  error?: string | null;
};

const EMPTY_ITEMS: ScatterItem[] = [
  { title: "Job demand", note: "Relevant public postings and recency", href: "#demand" },
  { title: "Pay", note: "Comparable disclosed salary only", href: "#pay" },
  { title: "Skills", note: "Counted once for each posting", href: "#skills" },
  { title: "Employers", note: "Frequency in this search sample", href: "#employers" },
];

function signalItems(brief?: MarketBrief | null): ScatterItem[] {
  if (!brief) return EMPTY_ITEMS;
  const insights = brief.insights ?? [];
  const first = (test: RegExp) => insights.find((item) => test.test(item.finding))?.finding;
  return [
    { title: "Job demand", note: first(/unique job postings|postings with a parseable date/i) ?? "Relevant job-ad sample", href: "#demand" },
    { title: "Pay", note: brief.recommendations?.salary_band ?? first(/pay|salary/i) ?? "No comparable pay data", href: "#pay" },
    { title: "Skills", note: brief.recommendations?.top_skills_to_feature?.slice(0, 3).join(" · ") || first(/skill/i) || "No skills extracted", href: "#skills" },
    { title: "Employers", note: first(/employers/i) ?? "Employer frequency in this sample", href: "#employers" },
  ];
}

function sectionForInsight(finding: string) {
  if (/salary|pay/i.test(finding)) return "pay";
  if (/skill/i.test(finding)) return "skills";
  if (/employer/i.test(finding)) return "employers";
  return "demand";
}

function Confidence({ value }: { value: Insight["confidence"] }) {
  return <span>{value} confidence</span>;
}

function InsightRow({ insight }: { insight: Insight }) {
  const sources = insight.source_posting_urls ?? [];
  return (
    <article className="insight">
      <p className="insight-finding">{insight.finding}</p>
      <div className="insight-meta">
        <Confidence value={insight.confidence} />
        <span className="meta-separator" aria-hidden="true">·</span>
        <span>Evidence n={insight.evidence_count}</span>
      </div>
      {insight.caveat && <p className="section-subtitle">{insight.caveat}</p>}
      {sources.length > 0 && (
        <div className="source-links" aria-label="Source job ads">
          {sources.slice(0, 5).map((url, index) => (
            <a key={`${url}-${index}`} href={url} target="_blank" rel="noreferrer">Ad {index + 1}</a>
          ))}
          {sources.length > 5 && <span className="section-subtitle">+{sources.length - 5} in the JSON brief</span>}
        </div>
      )}
    </article>
  );
}

function InsightSection({ id, title, subtitle, insights, empty }: {
  id: string;
  title: string;
  subtitle: string;
  insights: Insight[];
  empty: string;
}) {
  return (
    <section className="brief-section" id={id}>
      <h3>{title}</h3>
      <p className="section-subtitle">{subtitle}</p>
      {insights.length ? (
        <div className="insight-list">{insights.map((insight, index) => <InsightRow key={`${id}-${index}`} insight={insight} />)}</div>
      ) : <p className="empty-copy">{empty}</p>}
    </section>
  );
}

function downloadFile(filename: string, contents: string, mime: string) {
  const url = URL.createObjectURL(new Blob([contents], { type: mime }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

async function postJson(path: string, body: unknown): Promise<ScoutPayload> {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof payload.detail === "string" ? payload.detail : "The request could not be completed.");
  }
  return payload as ScoutPayload;
}

function ScoutApp() {
  const [request, setRequest] = useState("");
  const [answer, setAnswer] = useState("");
  const [useCache, setUseCache] = useState(true);
  const [working, setWorking] = useState(false);
  const [threadId, setThreadId] = useState<string | null>(null);
  const [brief, setBrief] = useState<MarketBrief | null>(null);
  const [markdown, setMarkdown] = useState<string | null>(null);
  const [pause, setPause] = useState<Clarification | null>(null);
  const [error, setError] = useState<string | null>(null);
  const items = useMemo(() => signalItems(brief), [brief]);
  const demand = brief?.insights?.filter((item) => sectionForInsight(item.finding) === "demand") ?? [];
  const pay = brief?.insights?.filter((item) => sectionForInsight(item.finding) === "pay") ?? [];
  const skills = brief?.insights?.filter((item) => sectionForInsight(item.finding) === "skills") ?? [];
  const employers = brief?.insights?.filter((item) => sectionForInsight(item.finding) === "employers") ?? [];

  const clearRun = () => {
    setThreadId(null);
    setRequest("");
    setAnswer("");
    setBrief(null);
    setMarkdown(null);
    setPause(null);
    setError(null);
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!request.trim() || working) return;
    setWorking(true);
    setError(null);
    setThreadId(null);
    setBrief(null);
    setPause(null);
    setMarkdown(null);
    try {
      const result = await postJson("/api/scout", { request: request.trim(), use_cache: useCache });
      setThreadId(result.thread_id);
      setBrief(result.brief ?? null);
      setPause(result.pause ?? null);
      setMarkdown(result.markdown ?? null);
      setError(result.error ?? null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "The agent could not complete this search.");
    } finally {
      setWorking(false);
      setAnswer("");
    }
  };

  const resume = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!answer.trim() || !threadId || working) return;
    setWorking(true);
    setError(null);
    try {
      const result = await postJson(`/api/scout/${encodeURIComponent(threadId)}/resume`, { answer: answer.trim() });
      setBrief(result.brief ?? null);
      setPause(result.pause ?? null);
      setMarkdown(result.markdown ?? null);
      setError(result.error ?? null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "The agent could not resume this search.");
    } finally {
      setWorking(false);
      setAnswer("");
    }
  };

  return (
    <main className="scout-frame">
      <div className="scout-column">
        <ColdEmailCrowdHero />

        {!pause ? (
          <form className="request-form" id="scout-form" onSubmit={submit}>
            <div className="field-wrap">
              <label className="field-label" htmlFor="hiring-request">Role and location</label>
              <input
                className="request-input"
                id="hiring-request"
                name="hiring-request"
                autoComplete="off"
                placeholder="e.g. Data Analyst, Bengaluru"
                value={request}
                onChange={(event) => setRequest(event.target.value)}
                disabled={working}
              />
              <label className="request-options">
                <input type="checkbox" checked={useCache} onChange={(event) => setUseCache(event.target.checked)} disabled={working} />
                <span>Reuse recent Adzuna results</span>
              </label>
            </div>
            <button className="primary-button" type="submit" disabled={!request.trim() || working}>
              {working ? "Reading the market…" : brief ? "Run another search" : "Scout the market"}
            </button>
          </form>
        ) : (
          <section className="clarify-block" aria-labelledby="clarify-title">
            <h2 id="clarify-title">A little more detail</h2>
            <p>{pause.why ?? "These details will make the search more useful."}</p>
            <ol>{(pause.questions ?? []).map((question, index) => <li key={`${question}-${index}`}>{question}</li>)}</ol>
            <form onSubmit={resume}>
              <label className="field-label" htmlFor="clarification-answer">Your answer</label>
              <textarea
                className="answer-input"
                id="clarification-answer"
                placeholder="Add the job family and city or region."
                value={answer}
                onChange={(event) => setAnswer(event.target.value)}
                disabled={working}
              />
              <div className="snapshot-actions">
                <button className="primary-button" type="submit" disabled={!answer.trim() || working || !threadId}>{working ? "Continuing…" : "Continue search"}</button>
                <button className="quiet-button" type="button" onClick={clearRun} disabled={working}>Start over</button>
              </div>
            </form>
          </section>
        )}

        {error && (
          <div className="error-block" role="alert">
            <span>{error}</span>
            <button className="quiet-button" type="button" onClick={clearRun}>Start another search</button>
          </div>
        )}
        {working && <p className="working-note" role="status">The agent is reading the request and assembling a sourced market snapshot.</p>}

        <div className="signal-field-wrap" id="market-signals">
          <ScatterList
            items={items}
            duration={0.9}
            stretch={0.85}
            blur={0.8}
            aberration={0.65}
            className="market-field"
          >
            <div className="signal-label"><strong>Market signals</strong><span>{brief ? "Select a topic to inspect the evidence" : "The brief will fill these sections"}</span></div>
          </ScatterList>
        </div>

        {brief ? (
          <section className="snapshot" aria-labelledby="snapshot-title">
            <header className="snapshot-head">
              <div>
                <p className="eyebrow">Market snapshot · Adzuna job ads</p>
                <h2 className="snapshot-title" id="snapshot-title">{brief.role} in {brief.location}</h2>
                <p className="snapshot-summary">{brief.summary}</p>
              </div>
              <div className="outlook" aria-label={`Hiring outlook: ${brief.hiring_outlook}`}>
                {brief.hiring_outlook}<br /><span className="section-subtitle">{brief.outlook_reason}</span>
              </div>
            </header>

            <div className="snapshot-actions" style={{ paddingTop: 12 }}>
              <button className="quiet-button" type="button" onClick={() => downloadFile("talent-market-brief.json", JSON.stringify(brief, null, 2), "application/json")}>Download JSON</button>
              {markdown && <button className="quiet-button" type="button" onClick={() => downloadFile("talent-market-brief.md", markdown, "text/markdown")}>Download Markdown</button>}
            </div>

            <div className="brief-grid">
              <InsightSection id="demand" title="Job demand" subtitle="Relevant postings and recency in this search" insights={demand} empty="No relevant posting evidence was available in this run." />
              <InsightSection id="pay" title="Pay disclosures" subtitle="Comparable employer-reported pay only" insights={pay} empty="No comparable salary data. The source must provide a known currency and pay period." />
              <InsightSection id="skills" title="Requested skills" subtitle="Normalized and counted once per posting" insights={skills} empty="No skills could be extracted from the returned descriptions." />
              <InsightSection id="employers" title="Hiring employers" subtitle="Frequency within the returned sample" insights={employers} empty="No employer frequency could be computed for this sample." />
            </div>

            <section className="recommendations" aria-label="Hiring recommendations">
              <div>
                <h3>Suggested title</h3>
                <p>{brief.recommendations.suggested_job_title || brief.role}</p>
              </div>
              <div>
                <h3>Salary band</h3>
                <p>{brief.recommendations.salary_band || "Not enough comparable pay data"}</p>
              </div>
              {brief.recommendations.top_skills_to_feature?.length > 0 && (
                <div>
                  <h3>Skills to feature</h3>
                  <ul className="skill-list">{brief.recommendations.top_skills_to_feature.map((skill) => <li key={skill}>{skill}</li>)}</ul>
                </div>
              )}
            </section>

            {brief.run_notes?.length > 0 && (
              <details className="run-notes">
                <summary>Run notes and assumptions</summary>
                <ul>{brief.run_notes.map((note, index) => <li key={`${note}-${index}`}>{note}</li>)}</ul>
              </details>
            )}
          </section>
        ) : !pause ? (
          <p className="footer-note">The snapshot uses public job ads as directional evidence. It does not estimate candidate supply or time-to-fill.</p>
        ) : null}
      </div>
    </main>
  );
}

export default ScoutApp;
