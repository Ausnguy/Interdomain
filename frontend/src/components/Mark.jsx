const SIZE = { low: 8, medium: 11, high: 14 }

/** Shape is the kind of event, size is the severity. */
export function Mark({ kind, severity = 'medium', label }) {
  const size = SIZE[severity]
  const shape = {
    visibility_loss: <circle cx="8" cy="8" r="5.6" fill="none" strokeWidth="4" />,
    origin_change: <path d="M8 .8 15.2 8H.8ZM.8 9.6h14.4L8 15.6Z" stroke="none" fill="currentColor" />,
    flapping: <path d="M1 12 4.5 4 8 12l3.5-8L15 12" fill="none" strokeWidth="3" strokeLinejoin="round" strokeLinecap="round" />,
  }[kind]

  return (
    <svg className={`mark mark-${kind}`} width={size} height={size} viewBox="0 0 16 16" stroke="currentColor" role={label ? 'img' : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
      {shape}
    </svg>
  )
}
