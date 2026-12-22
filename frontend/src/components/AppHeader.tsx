import { Logo } from "./Logo";

/** The header of the start page and the Legal Notices: the ODOS logo with its subtitle and the way to the documents. On the
 *  Legal Notices page the links lead back to the workspace. */
export function AppHeader({ legal = false }: { legal?: boolean }) {
  return (
    <header className="site-nav">
      <a className="brand-link" href={legal ? "#/" : "#top"} aria-label="ODOS workspace"><Logo /></a>
      <nav className="nav-links" aria-label="Workspace">
        <a href={legal ? "#/" : "#library"} aria-current={legal ? undefined : "page"}>Documents</a>
        {legal && <a href="#/legal" aria-current="page">Legal Notices</a>}
      </nav>
    </header>
  );
}
