import { PRODUCT_NAME } from "../config";

// Small paper-with-a-trail mark. Uses the theme accent so it works in light and dark.
export function Logo({ size = 22 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" fill="none" aria-hidden="true" className="logo">
      <rect width="32" height="32" rx="8" fill="var(--acc)" />
      <path d="M10 7h8l5 5v13a1 1 0 0 1-1 1H10a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1Z" fill="var(--on-acc)" />
      <path d="M18 7v5h5" stroke="var(--acc)" strokeWidth="1.6" strokeLinejoin="round" />
      <path d="M12.5 17h7M12.5 20.5h4" stroke="var(--acc)" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}

export default function Brand() {
  return (
    <h1 className="brand">
      <Logo />
      <span>{PRODUCT_NAME}</span>
    </h1>
  );
}