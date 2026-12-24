// The page that failed to load is passed in the address; main.js only lets the window go to EcomMind itself.
const retry = document.getElementById('retry')
retry.href = new URLSearchParams(location.search).get('retry')
retry.focus()
addEventListener('online', () => retry.click())
