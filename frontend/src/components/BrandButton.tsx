import { Logo } from "./Logo";

/** The ODOS branding as one button that leads to the documents. */
export function BrandButton({ onClick }: { onClick: () => void }) {
  return (
    <button type="button" className="brand-btn" onClick={onClick} aria-label="ODOS home" title="All documents">
      <Logo compact />
    </button>
  );
}
