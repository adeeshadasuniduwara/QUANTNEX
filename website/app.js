(() => {
  'use strict';
  const clock = document.getElementById('sl-clock');
  const date = document.getElementById('sl-date');
  const footerTime = document.getElementById('footer-time');
  const year = document.getElementById('year');
  const timeFormat = new Intl.DateTimeFormat('en-LK', {
    timeZone: 'Asia/Colombo', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false
  });
  const shortTime = new Intl.DateTimeFormat('en-LK', {
    timeZone: 'Asia/Colombo', hour: '2-digit', minute: '2-digit', hour12: false
  });
  const dateFormat = new Intl.DateTimeFormat('en-LK', {
    timeZone: 'Asia/Colombo', weekday: 'short', day: '2-digit', month: 'short', year: 'numeric'
  });
  function updateClock() {
    const now = new Date();
    if (clock) clock.textContent = timeFormat.format(now);
    if (date) date.textContent = dateFormat.format(now);
    if (footerTime) footerTime.textContent = shortTime.format(now);
    if (year) year.textContent = new Intl.DateTimeFormat('en', {timeZone: 'Asia/Colombo', year: 'numeric'}).format(now);
  }
  updateClock();
  window.setInterval(updateClock, 1000);

  const menu = document.getElementById('menu-toggle');
  const nav = document.getElementById('primary-nav');
  if (menu && nav) {
    menu.addEventListener('click', () => {
      const expanded = menu.getAttribute('aria-expanded') === 'true';
      menu.setAttribute('aria-expanded', String(!expanded));
      nav.classList.toggle('open', !expanded);
    });
    nav.querySelectorAll('a').forEach(link => link.addEventListener('click', () => {
      nav.classList.remove('open');
      menu.setAttribute('aria-expanded', 'false');
    }));
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        nav.classList.remove('open');
        menu.setAttribute('aria-expanded', 'false');
      }
    });
  }
})();
