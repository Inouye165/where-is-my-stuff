import { dataArgsAttr, escapeHtml } from './dom.js';

export function syncSlotCarousel(track) {
  if (!track) return;
  const wrap = track.closest('.cgrid-slot-carousel-wrap');
  if (!wrap) return;
  const itemCount = track.children ? track.children.length : 0;
  const maxScroll = Math.max(0, track.scrollWidth - track.clientWidth);
  const overflowing = itemCount > 1 && maxScroll > 2;
  wrap.classList.toggle('is-overflowing', overflowing);
  wrap.classList.toggle('can-prev', overflowing && track.scrollLeft > 2);
  wrap.classList.toggle('can-next', overflowing && track.scrollLeft < maxScroll - 2);
}

export function syncAllSlotCarousels() {
  document.querySelectorAll('.cgrid-slot-carousel').forEach(syncSlotCarousel);
}

export function scrollSlotCarousel(btn, dir) {
  const wrap = btn?.closest('.cgrid-slot-carousel-wrap');
  const track = wrap?.querySelector('.cgrid-slot-carousel');
  if (!track) return;
  const step = Math.max(180, Math.round(track.clientWidth * 0.65));
  track.scrollBy({ left: dir * step, behavior: 'smooth' });
}

export function handleSlotCarouselWheel(event, track) {
  if (!track) return;
  if (Math.abs(event.deltaY) > Math.abs(event.deltaX) && track.scrollWidth > track.clientWidth + 2) {
    event.preventDefault();
    track.scrollLeft += event.deltaY;
  }
}

if (typeof window !== 'undefined') {
  window.addEventListener('resize', syncAllSlotCarousels);
}

export function renderSlotCarouselHtml(photos, options = {}) {
  if (!Array.isArray(photos) || photos.length === 0) return '';
  const extraClass = options?.className ? ` ${escapeHtml(String(options.className).trim())}` : '';
  const trailing = options?.trailingAddAction;
  const trailingAdd = trailing && trailing.action
    ? `
      <button
        type="button"
        class="cgrid-slot-thumb cgrid-slot-add-tile"
        title="${escapeHtml(trailing.label || 'Add photo')}"
        aria-label="${escapeHtml(trailing.label || 'Add photo')}"
        data-action="${escapeHtml(trailing.action)}"
        ${trailing.args !== undefined ? dataArgsAttr(trailing.args) : ''}
        data-stop-propagation
      >+</button>
    `
    : '';
  return `
    <div class="cgrid-slot-carousel-wrap${extraClass}">
      <button
        type="button"
        class="cgrid-carousel-arrow prev"
        aria-label="Scroll carousel left"
        data-action="scrollSlotCarousel"
        ${dataArgsAttr([{ $ref: 'el' }, -1])}
        data-stop-propagation
      >‹</button>
      <div
        class="cgrid-slot-carousel"
        data-scroll-action="syncSlotCarousel"
        ${dataArgsAttr([{ $ref: 'el' }], 'data-scroll-args')}
        data-wheel-action="handleSlotCarouselWheel"
        ${dataArgsAttr([{ $ref: 'event' }, { $ref: 'el' }], 'data-wheel-args')}
      >
        ${photos.map(p => {
          const safeNavId = Number(p.navId) || 0;
          const label = p.label || p.caption || 'Photo';
          let actionName = 'openLightbox';
          let actionArgs = [p.url || '', label];
          if (p.navType === 'overall') {
            actionName = 'openOverallPhotoViewer';
            actionArgs = [Number(p.locationId) || safeNavId, Number(p.overallIndex) || 0];
          } else if (p.navType === 'item' && safeNavId) {
            actionName = 'navToItem';
            actionArgs = [safeNavId];
          } else if (safeNavId) {
            actionName = 'navToDrawer';
            actionArgs = [safeNavId, true];
          }
          return `
            <button
              type="button"
              class="cgrid-slot-thumb"
              title="${escapeHtml(label)}"
              aria-label="${escapeHtml(label)}"
              data-action="${actionName}"
              ${dataArgsAttr(actionArgs)}
              data-stop-propagation
            >
              <img src="${escapeHtml(p.thumb)}" alt="${escapeHtml(label)}" loading="lazy">
            </button>
          `;
        }).join('')}
        ${trailingAdd}
      </div>
      <button
        type="button"
        class="cgrid-carousel-arrow next"
        aria-label="Scroll carousel right"
        data-action="scrollSlotCarousel"
        ${dataArgsAttr([{ $ref: 'el' }, 1])}
        data-stop-propagation
      >›</button>
    </div>
  `;
}
