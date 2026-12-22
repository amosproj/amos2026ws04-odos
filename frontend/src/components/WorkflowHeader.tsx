import type { ReactNode } from "react";
import { BrandButton } from "./BrandButton";

/** A long name is shortened in its middle: versions of one regulation often differ only at the end of the file name. */
function DocumentName({ name }: { name: string }) {
  return name.length <= 24 ? <span className="crumb-start">{name}</span> : <><span className="crumb-start">{name.slice(0, -11)}</span><span className="crumb-end">{name.slice(-11)}</span></>;
}

/** The header of the workflow pages, one row: the logo, the document that is open (with the way back to all documents), the workflow
 *  steps (`children`), then `end`: running validations and help. */
export function WorkflowHeader({ documentName, documentTitle, onHome, end, children }: { documentName?: string; /** the title in the document itself, when the name is its file */ documentTitle?: string; onHome: () => void; end?: ReactNode; children?: ReactNode }) {
  return (
    <header className="rex-top">
      <div className="rex-top-start">
        <BrandButton onClick={onHome} />
        <nav className="crumbs" aria-label="Breadcrumb">
          <button type="button" className="crumb-link" onClick={onHome}>Documents</button>
          {documentName && <><span className="crumb-sep" aria-hidden="true">/</span><span className="crumb-doc" title={documentTitle && documentTitle !== documentName ? `${documentName}\n${documentTitle}` : documentName} aria-current="page"><DocumentName name={documentName} /></span></>}
        </nav>
      </div>
      <div className="rex-top-center">{children}</div>
      <div className="rex-top-end">
        {end}
      </div>
    </header>
  );
}
