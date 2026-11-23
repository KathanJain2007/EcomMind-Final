// Holds a white page until IntroSplash takes over, so the dark theme can't flash first.
// Kept as a file (not inline) so the Content-Security-Policy can forbid inline scripts.
try {
  if (!sessionStorage.getItem('ecommind-intro-played') && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
    var boot = document.createElement('div')
    boot.id = 'intro-boot'
    boot.style.cssText = 'position:fixed;inset:0;z-index:100;background:#fff'
    document.body.appendChild(boot)
  }
} catch (e) {}
