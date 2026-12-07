import { CONSENT_KEY, CONSENT_VERSION, sixMonthsAfter, readConsent, configured, safePage, serviceId, clearCookies } from './analytics_policy.js';

let config;
let frame;
let ready = false;
let body;
let pageSent = false;
let servicesSeen = new WeakSet();
let navigating = false;
let hadValidConsent = false;
let agreementDate;
let previousChoice;
let fromWelcome = false;
let storageFailed = false;
const panel = () => document.getElementById('analytics-consent');
const manage = () => document.querySelector('[data-analytics-manage]');
const consent = () => storageFailed ? null : readConsent();
const consentAllowsAnalytics = (candidate = config) => configured(candidate) && consent()?.choice === 'accepted';
const permitted = () => consentAllowsAnalytics() && config.page && !navigating;
const visible = element => element?.isConnected && element.getClientRects().length > 0
    && getComputedStyle(element).visibility !== 'hidden' && document.visibilityState === 'visible';

function stop(erase = true) {
    ready = false;
    if (frame) {
        // Synchronous opt-out before destroying the context (including an in-flight tag).
        try {
            if (erase) frame.contentWindow.stopAudienceTransport?.();
            frame.contentWindow[`ga-disable-${config.id}`] = true;
            if (frame.contentWindow.dataLayer) frame.contentWindow.dataLayer.length = 0;
        } catch { /* A failed/blocked frame is already unable to collect. */ }
        frame.remove();
        frame = null;
    }
    if (erase) clearCookies(config);
}

function showPanel(view) {
    const dialog = panel();
    const welcome = view === 'welcome';
    const active = configured(config);
    const title = welcome ? 'analytics-welcome-title' : 'analytics-detail-title';
    dialog.dataset.view = view;
    dialog.querySelector('[data-analytics-welcome]').hidden = !welcome;
    dialog.querySelector('[data-analytics-details]').hidden = welcome;
    dialog.setAttribute('aria-labelledby', title);
    if (!welcome) {
        const toggle = dialog.querySelector('#analytics-audience');
        toggle.checked = active && consent()?.choice === 'accepted';
        toggle.disabled = !active;
        toggle.hidden = !active;
        dialog.querySelector('#analytics-explanation').hidden = !active;
        dialog.querySelector('[data-analytics-information]').hidden = active;
        dialog.querySelector('[data-analytics-save]').hidden = !active;
    }
    document.querySelector('[data-analytics-status]').textContent = '';
    if (!dialog.open) dialog.showModal();
    dialog.scrollTop = 0;
    document.getElementById(title).focus({ preventScroll: true });
}

function closePanel(returnFocus = false) {
    panel()?.close();
    fromWelcome = false;
    if (manage()) {
        manage().hidden = false;
        if (returnFocus) manage().focus({ preventScroll: true });
    }
}

function cancelPanel() {
    if (fromWelcome) {
        fromWelcome = false;
        showPanel('welcome');
        panel().querySelector('[data-analytics-customize]').focus();
    } else {
        closePanel(true);
    }
}

function updatePanel(record, newPage) {
    const dialog = panel();
    if (!dialog) return;
    if (newPage || record?.date !== previousChoice?.date || record?.choice !== previousChoice?.choice) {
        const wasOpen = dialog.open;
        closePanel(wasOpen);
        const privacyPath = dialog.querySelector('a').pathname;
        if (configured(config) && !record && !storageFailed && location.pathname !== privacyPath) {
            manage().hidden = true;
            showPanel('welcome');
        }
    }
    previousChoice = record;
}

function recoverRefusal() {
    if (readConsent()?.choice === 'refused') return 'Votre refus est déjà enregistré.';
    try {
        localStorage.removeItem(CONSENT_KEY);
    } catch { /* Check the actual shared state even if removal failed. */ }
    try {
        if (localStorage.getItem(CONSENT_KEY) === null) {
            return 'La mesure d’audience est désactivée. Votre refus n’a pas pu être mémorisé. Votre choix sera redemandé lors d’une prochaine visite.';
        }
    } catch { /* Without a readable result we cannot confirm withdrawal elsewhere. */ }
    return 'Le retrait n’a pas pu être mémorisé. La mesure d’audience est désactivée dans cet onglet. Un ancien accord peut encore s’appliquer dans un autre onglet ou après rechargement.';
}

function applyChoice(choice) {
    if (choice === 'refused') stop();
    const date = Date.now();
    try {
        localStorage.setItem(CONSENT_KEY, JSON.stringify({ version: CONSENT_VERSION, choice, date, expires: sixMonthsAfter(date) }));
        storageFailed = false;
    } catch {
        storageFailed = true;
        if (choice !== 'refused') stop();
        closePanel(true);
        document.querySelector('[data-analytics-status]').textContent = choice === 'refused'
            ? recoverRefusal()
            : 'Le choix ne peut pas être mémorisé. La mesure d’audience reste désactivée dans cet onglet.';
        return;
    }
    closePanel(true);
    sync();
}

function start() {
    if (!permitted() || frame) return;
    frame = document.createElement('iframe');
    frame.hidden = true;
    frame.tabIndex = -1;
    frame.setAttribute('aria-hidden', 'true');
    frame.title = 'Mesure d’audience';
    frame.referrerPolicy = 'no-referrer';
    frame.src = config.framePath;
    // Outside the Turbo-replaced body: no iframe or third-party script in snapshots.
    document.documentElement.append(frame);
}

function emit(name, id, context) {
    if (!permitted() || !ready || !frame || !visible(document.body)) return false;
    frame.contentWindow.postMessage({ type: 'audience:event', name, path: config.page.path, id, context }, location.origin);
    return true;
}

function displayed() {
    const currentBody = document.body;
    // Two frames let insertion paint; discarded/hidden/preview content is never counted.
    requestAnimationFrame(() => requestAnimationFrame(() => {
        if (currentBody !== body || currentBody !== document.body || document.documentElement.hasAttribute('data-turbo-preview') || !visible(currentBody)) return;
        if (!pageSent && emit('page_view')) pageSent = true;
        document.querySelectorAll('[data-analytics-service]').forEach(element => {
            if (!servicesSeen.has(element) && visible(element) && serviceId(element.dataset.analyticsService)) {
                const context = element.dataset.displayContext === 'catalogue_ajax' ? 'catalogue_ajax' : 'service_page';
                if (emit('view_service', element.dataset.analyticsService, context)) servicesSeen.add(element);
            }
        });
    }));
}

function sync() {
    if (document.documentElement.hasAttribute('data-turbo-preview')) return;
    const node = document.querySelector('[data-analytics-config]');
    if (!node) { stop(); return; }
    try { config = JSON.parse(node.dataset.analyticsConfig); } catch { stop(); return; }
    config.page = config.page && safePage(config, config.page.path);
    const newPage = body !== document.body;
    if (newPage) {
        body = document.body;
        pageSent = false;
        servicesSeen = new WeakSet();
        navigating = false;
    }
    updatePanel(consent(), newPage);
    hadValidConsent = consentAllowsAnalytics();
    const nextAgreement = hadValidConsent ? consent()?.date : undefined;
    if (nextAgreement !== agreementDate) {
        stop(!hadValidConsent);
        pageSent = false;
        servicesSeen = new WeakSet();
        agreementDate = nextAgreement;
    }
    if (!hadValidConsent) {
        stop(); // Disabled integration or missing/refused/invalid/expired consent: erase cookies.
    } else if (!config.page || navigating) {
        stop(false); // An excluded page stops collection, not the visitor's valid consent.
    } else {
        start();
        displayed();
    }
}

window.addEventListener('message', event => {
    if (!frame || event.source !== frame.contentWindow || event.origin !== location.origin || !permitted()) return;
    if (event.data?.type === 'audience:frame') {
        frame.contentWindow.postMessage({ type: 'audience:init', path: config.page.path }, location.origin);
    } else if (event.data?.type === 'audience:ready') {
        ready = true;
        displayed(); // Only the currently displayed page; no interaction backlog.
    }
});

document.addEventListener('click', event => {
    if (!(event.target instanceof Element)) return;
    if (event.target.closest('[data-analytics-manage]')) {
        fromWelcome = false;
        showPanel('details');
        return;
    }
    if (panel()?.open && panel().contains(event.target)) {
        if (event.target.closest('[data-analytics-customize]')) {
            fromWelcome = true;
            showPanel('details');
        } else if (event.target.closest('[data-analytics-close]')) {
            cancelPanel();
        } else if (configured(config)) {
            const choice = event.target.closest('[data-analytics-choice]')?.dataset.analyticsChoice;
            if (panel().dataset.view === 'welcome' && ['accepted', 'refused'].includes(choice)) applyChoice(choice);
            if (panel().dataset.view === 'details' && event.target.closest('[data-analytics-save]')) {
                applyChoice(panel().querySelector('#analytics-audience').checked ? 'accepted' : 'refused');
            }
        }
        return;
    }
    const link = event.target.closest('[data-analytics-event]');
    if (!link || !serviceId(link.dataset.serviceId)) return;
    const name = link.dataset.analyticsEvent;
    if (name === 'discover_session_click' && link.dataset.displayContext === 'home_featured') {
        emit(name, link.dataset.serviceId, 'home_featured');
    } else if (name === 'reserve_click') {
        emit(name, link.dataset.serviceId, link.closest('[data-analytics-service]')?.dataset.displayContext === 'catalogue_ajax' ? 'catalogue_ajax' : 'service_page');
    }
    // No preventDefault, timeout, event_callback or dependency on Google for links.
}, true);
document.addEventListener('keydown', event => {
    const dialog = panel();
    if (!dialog?.open) return;
    if (event.key === 'Escape') {
        event.preventDefault();
        cancelPanel();
        return;
    }
    if (event.key !== 'Tab') return;
    const controls = Array.from(dialog.querySelectorAll('button, a[href], input:enabled'))
        .filter(control => control.getClientRects().length);
    const first = controls[0];
    const last = controls.at(-1);
    if (event.shiftKey && (document.activeElement === first || document.activeElement.matches('h2'))) {
        event.preventDefault();
        last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
    }
});
document.addEventListener('cancel', event => {
    if (event.target !== panel()) return;
    event.preventDefault();
    cancelPanel();
}, true);
document.addEventListener('turbo:before-cache', () => {
    closePanel();
    if (manage()) manage().hidden = true;
    const notice = document.querySelector('[data-analytics-status]');
    if (notice) notice.textContent = '';
});

document.addEventListener('turbo:before-visit', event => {
    const target = new URL(event.detail.url, location.origin);
    if (!config?.page || target.origin !== location.origin || !safePage(config, target.pathname)) {
        event.preventDefault();
        navigating = true;
        stop(!consentAllowsAnalytics());
        location.assign(target.href);
    }
});
document.addEventListener('turbo:before-render', event => {
    const node = event.detail.newBody.querySelector('[data-analytics-config]');
    let next;
    try { next = JSON.parse(node?.dataset.analyticsConfig || '{}'); } catch { /* Fail closed. */ }
    if (!next?.page || !configured(next)) stop(!consentAllowsAnalytics(next ?? null));
    navigating = true;
});
document.addEventListener('turbo:load', sync);
document.addEventListener('DOMContentLoaded', sync);
document.addEventListener('analytics:service-displayed', displayed);
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') sync(); });
window.addEventListener('storage', event => {
    if (event.key === CONSENT_KEY || event.key === null) {
        sync();
    }
});
window.addEventListener('pagehide', () => { navigating = true; stop(!consentAllowsAnalytics()); });
window.addEventListener('pageshow', event => {
    if (event.persisted) { body = null; navigating = false; sync(); }
});
setInterval(() => {
    // Consent can expire on a private page where cookies remain but no frame exists.
    if (config && (previousChoice?.date !== consent()?.date || hadValidConsent !== consentAllowsAnalytics())) {
        sync();
    } else if (frame && !permitted()) {
        stop(!consentAllowsAnalytics());
    }
}, 1000);
if (document.readyState !== 'loading') sync();
