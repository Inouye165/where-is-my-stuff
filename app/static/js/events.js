/**
 * Centralized Delegated Event Dispatcher
 * Supports data-action, data-change-action, data-input-action, data-submit-action,
 * data-keydown-action, data-paste-action, data-scroll-action, data-wheel-action,
 * and drag-and-drop data-drag*-action / data-drop-action attributes.
 */

const actionRegistry = new Map();

export function registerActions(actions) {
  if (!actions || typeof actions !== 'object') return;
  for (const [name, fn] of Object.entries(actions)) {
    if (typeof fn === 'function') {
      actionRegistry.set(name, fn);
    }
  }
}

export function unregisterAction(name) {
  actionRegistry.delete(name);
}

export function getRegisteredAction(name) {
  return actionRegistry.get(name);
}

function parseArgs(rawArgs) {
  if (rawArgs === undefined || rawArgs === null || rawArgs === '') {
    return null;
  }
  try {
    return JSON.parse(rawArgs);
  } catch {
    return rawArgs;
  }
}

function isSpecialRef(val, refNames) {
  return Boolean(
    val &&
      typeof val === 'object' &&
      !Array.isArray(val) &&
      Object.keys(val).length === 1 &&
      typeof val.$ref === 'string' &&
      refNames.includes(val.$ref)
  );
}

function resolveArg(val, event, el) {
  if (isSpecialRef(val, ['event', 'el', 'value', 'checked'])) {
    if (val.$ref === 'event') return event;
    if (val.$ref === 'el') return el;
    if (val.$ref === 'value') return el?.value;
    if (val.$ref === 'checked') return Boolean(el?.checked);
  }
  return val;
}

async function dispatchElementAction(el, attrName, argsAttrName, event) {
  const actionName = el.dataset?.[attrName];
  if (!actionName) return;
  const fn = actionRegistry.get(actionName);
  if (typeof fn !== 'function') return;

  if (el.dataset.preventDefault !== undefined || attrName === 'submitAction') {
    event.preventDefault();
  }
  if (el.dataset.stopPropagation !== undefined) {
    event.stopPropagation();
  }

  const rawArgs = el.dataset?.[argsAttrName] ?? el.dataset?.args;
  const parsed = parseArgs(rawArgs);
  if (parsed === null) {
    return fn(event, el);
  }
  if (Array.isArray(parsed)) {
    const hasExplicitEventOrEl = parsed.some((item) => isSpecialRef(item, ['event', 'el']));
    const resolved = parsed.map((item) => resolveArg(item, event, el));
    if (hasExplicitEventOrEl) {
      return fn(...resolved);
    }
    return fn(...resolved, event, el);
  }
  return fn(resolveArg(parsed, event, el), event, el);
}

const BUBBLING_EVENT_BINDINGS = [
  { eventType: 'click', selector: '[data-action]', datasetKey: 'action', argsKey: 'args' },
  { eventType: 'change', selector: '[data-change-action]', datasetKey: 'changeAction', argsKey: 'changeArgs' },
  { eventType: 'input', selector: '[data-input-action]', datasetKey: 'inputAction', argsKey: 'inputArgs' },
  { eventType: 'submit', selector: '[data-submit-action]', datasetKey: 'submitAction', argsKey: 'submitArgs' },
  { eventType: 'paste', selector: '[data-paste-action]', datasetKey: 'pasteAction', argsKey: 'pasteArgs' },
  { eventType: 'dragstart', selector: '[data-dragstart-action]', datasetKey: 'dragstartAction', argsKey: 'dragstartArgs' },
  { eventType: 'dragover', selector: '[data-dragover-action]', datasetKey: 'dragoverAction', argsKey: 'dragoverArgs' },
  { eventType: 'dragleave', selector: '[data-dragleave-action]', datasetKey: 'dragleaveAction', argsKey: 'dragleaveArgs' },
  { eventType: 'dragend', selector: '[data-dragend-action]', datasetKey: 'dragendAction', argsKey: 'dragendArgs' },
  { eventType: 'drop', selector: '[data-drop-action]', datasetKey: 'dropAction', argsKey: 'dropArgs' },
];

export function initDelegatedEvents(root = typeof document !== 'undefined' ? document : null) {
  if (!root || typeof root.addEventListener !== 'function') return;

  for (const binding of BUBBLING_EVENT_BINDINGS) {
    root.addEventListener(binding.eventType, (event) => {
      const target = event.target?.closest?.(binding.selector);
      if (target) {
        void dispatchElementAction(target, binding.datasetKey, binding.argsKey, event);
      }
    });
  }

  root.addEventListener(
    'scroll',
    (event) => {
      const target = event.target?.matches?.('[data-scroll-action]') ? event.target : null;
      if (target) {
        void dispatchElementAction(target, 'scrollAction', 'scrollArgs', event);
      }
    },
    true
  );

  root.addEventListener(
    'wheel',
    (event) => {
      const target = event.target?.closest?.('[data-wheel-action]');
      if (target) {
        void dispatchElementAction(target, 'wheelAction', 'wheelArgs', event);
      }
    },
    { passive: false }
  );

  root.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' || event.key === ' ') {
      const btnRole = event.target?.closest?.('[role="button"][tabindex="0"]');
      if (btnRole && event.target === btnRole) {
        const tag = (btnRole.tagName || '').toUpperCase();
        if (!['BUTTON', 'A', 'INPUT', 'TEXTAREA', 'SELECT'].includes(tag)) {
          event.preventDefault();
          btnRole.click();
          return;
        }
      }
    }
    const target = event.target?.closest?.('[data-keydown-action]');
    if (target) {
      void dispatchElementAction(target, 'keydownAction', 'keydownArgs', event);
    }
  });
}
