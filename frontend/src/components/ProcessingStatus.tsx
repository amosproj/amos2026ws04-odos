import { useEffect, useState } from "react";
import { stageLabel } from "../demo/live";

const elapsedText = (seconds: number) => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")} min`;

/** What the backend is doing right now and since when. The bar is indeterminate on purpose: the backend reports stages, not progress. */
export function ProcessingStatus({ stage, name, since }: { stage: string; /** the file being processed */ name?: string; /** when it was started */ since?: number }) {
  const label = stageLabel(stage);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return (
    <div className="demo-processing">
      <p className="demo-processing-label"><span role="status" aria-live="polite">{label}</span>{since !== undefined && <span className="muted demo-elapsed">{elapsedText(Math.max(0, Math.floor((now - since) / 1000)))}</span>}</p>
      <div className="demo-bar" role="progressbar" aria-label={name ? `Processing ${name}` : "Processing document"} aria-valuetext={label}><span /></div>
      {stage !== "cancelling" && <p className="muted small demo-hint">{stage === "uploading"
        ? "Keep this page open until the file is uploaded."
        : "Large documents take several minutes. You can work on other documents meanwhile; this one stays in the library below."}</p>}
    </div>
  );
}
