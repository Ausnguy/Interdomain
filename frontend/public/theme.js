// Runs before the page paints, to avoid a flash of the wrong theme.
try {
  const saved = localStorage.getItem('theme')
  if (saved === 'day' || saved === 'night') document.documentElement.dataset.theme = saved
} catch {
  // Storage can be blocked. The system setting still applies.
}
