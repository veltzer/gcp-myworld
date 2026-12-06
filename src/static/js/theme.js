// The user's theme (Settings), as the last page they saw kept it, set before
// anything is drawn: no flash of the other one. A plain script in the page's
// head, not a module, so it runs before the page is laid out.
try {
	const theme = localStorage.getItem("theme");
	if (theme === "light" || theme === "dark") {
		document.documentElement.dataset.theme = theme;
	}
} catch {
	// no storage here: the device's theme
}
