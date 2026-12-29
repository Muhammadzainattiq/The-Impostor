/* Runs before the page is drawn, so a chosen theme never flashes. */
try { const theme = localStorage.getItem('theme'); if (theme) document.documentElement.dataset.theme = theme; } catch { /* private mode: the system's theme it is */ }
