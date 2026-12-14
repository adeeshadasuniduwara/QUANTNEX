(() => {
  'use strict';
  const clock = document.getElementById('sl-clock');
  const year = document.getElementById('year');
  const timeFormat = new Intl.DateTimeFormat('en-LK', {
    timeZone: 'Asia/Colombo', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: true
  });
  const dateFormat = new Intl.DateTimeFormat('en-LK', {
    timeZone: 'Asia/Colombo', day: '2-digit', month: 'short', year: 'numeric'
  });
  function updateSriLankaClock() {
    const now = new Date();
    if (clock) clock.textContent = dateFormat.format(now) + ' · ' + timeFormat.format(now);
    if (year) year.textContent = new Intl.DateTimeFormat('en', {timeZone:'Asia/Colombo',year:'numeric'}).format(now);
  }
  updateSriLankaClock();
  window.setInterval(updateSriLankaClock, 1000);

  const menu = document.getElementById('menu');
  const nav = document.getElementById('navlinks');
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
  }
  const items = document.querySelectorAll('.reveal');
  if ('IntersectionObserver' in window) {
    const observer = new IntersectionObserver(entries => {
      entries.forEach(entry => {
        if (entry.isIntersecting) {
          entry.target.classList.add('visible');
          observer.unobserve(entry.target);
        }
      });
    }, {threshold: 0.12});
    items.forEach(item => observer.observe(item));
  } else {
    items.forEach(item => item.classList.add('visible'));
  }
})();