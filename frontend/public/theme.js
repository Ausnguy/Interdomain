// Runs before the page paints, so a saved theme never flashes the other one.
try {
  const saved = localStorage.getItem('theme')
  if (saved === 'day' || saved === 'night') document.documentElement.dataset.theme = saved
} catch {
  // Storage can be blocked. The system setting still applies.
}
