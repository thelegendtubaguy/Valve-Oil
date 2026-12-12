// The Write tag button's icon, apart from the dialog it opens, which loads when first opened.
export function WriteTagIcon({ size = 15 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d="M6 8.32a7.43 7.43 0 0 1 0 7.36" />
      <path d="M9.46 6.21a11.76 11.76 0 0 1 0 11.58" />
      <path d="m20.5 12.5-6.6 6.6-3 .9.9-3 6.6-6.6a1.5 1.5 0 0 1 2.1 2.1Z" />
    </svg>
  )
}

