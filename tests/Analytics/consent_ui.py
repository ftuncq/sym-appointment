"""Browser checks for consent, keyboard navigation and optional offline calendar assets."""
from contextlib import contextmanager
from datetime import date, timedelta
import json


def check_consent_ui(browser, checks, origin, with_calendar):
    check_existing_choices(browser, checks)
    for removal_blocked in (False, True):
        check_failed_withdrawal(browser, checks, removal_blocked)
    check_layout(browser, checks)
    if with_calendar:
        check_booking(browser, checks, origin)


def check_existing_choices(b, checks):
    # Existing v1 records must survive a visit and an abandoned edit byte for byte.
    b.reset()
    b.click('[data-analytics-customize]')
    b.click('#analytics-audience')
    for kind in ('mousePressed', 'mouseReleased'):
        b.call('Input.dispatchMouseEvent', {'type':kind, 'x':2, 'y':2, 'button':'left', 'clickCount':1})
    assert b.evaluate('localStorage.getItem("audience-consent")') is None
    b.click('[data-analytics-details] a')
    b.wait('location.pathname === "/politique-de-confidentialite" && !document.querySelector("dialog").open')
    assert not b.tag_requests and not b.events()
    checks.append('backdrop never grants consent; privacy policy can be read with no stored decision')
    b.call('Page.addScriptToEvaluateOnNewDocument', {'source': """
        window.openedConsentDialogs = 0;
        const show = HTMLDialogElement.prototype.showModal;
        HTMLDialogElement.prototype.showModal = function() {
            if (this.id === 'analytics-consent') window.openedConsentDialogs++;
            return show.call(this);
        };
    """})
    for choice in ('refused', 'accepted'):
        record = b.evaluate(f'''(() => {{
            const today = new Date();
            const date = Date.UTC(today.getUTCFullYear(), today.getUTCMonth()-1, 4);
            const expiry = new Date(date);
            expiry.setUTCMonth(expiry.getUTCMonth()+6);
            const value = JSON.stringify({{version:1,choice:{json.dumps(choice)},date,expires:expiry.getTime()}});
            localStorage.setItem("audience-consent", value);
            return value;
        }})()''')
        b.go('/')
        opened = b.evaluate('window.openedConsentDialogs')
        assert opened == 0, (choice, opened, b.evaluate('localStorage.getItem("audience-consent")'), record)
        b.click('[data-analytics-manage]')
        assert b.evaluate('document.querySelector("#analytics-audience").checked') == (choice == 'accepted')
        b.click('#analytics-audience')
        b.key('Escape', 27)
        assert b.evaluate('document.activeElement.matches("[data-analytics-manage]")')
        assert b.evaluate('localStorage.getItem("audience-consent")') == record
    checks.append('legacy accepted and refused records: no prompt flash, correct switch, original record and expiry preserved')

    with measured_second_tab(b) as second:
        second.click('[data-analytics-manage]')
        b.call('Page.bringToFront')
        b.save_choice(False)
        prior = len(second.commands)
        second.wait('!document.querySelector("iframe") && !document.querySelector("dialog").open')
        assert not second.analytics_cookies()
        second.click('[data-analytics-manage]')
        assert not second.evaluate('document.querySelector("#analytics-audience").checked')
        assert len(second.commands) == prior
    checks.append('saving withdrawal stops already-active second tab, cleans cookies and discards stale open preferences')


@contextmanager
def measured_second_tab(b):
    # Attach interception before loading a public page in the new tab.
    target = b.call('Target.createTarget', {'url':'about:blank'})['targetId']
    second = type(b)()
    try:
        assert second.call('Target.getTargetInfo')['targetInfo']['targetId'] == target
        second.call('Network.enable')
        second.call('Fetch.enable', {'patterns':[{'urlPattern':'*','requestStage':'Request'}]})
        second.go('/rendez-vous/types/1')
        second.wait('!!document.querySelector("iframe")')
        second.settle()
        assert second.tag_requests == 1 and second.events('page_view')
        yield second
    finally:
        b.call('Target.closeTarget', {'targetId':target})
        second.sock.close()


def check_failed_withdrawal(b, checks, removal_blocked):
    b.reset()
    b.click('[data-analytics-choice=accepted]')
    assert b.events('page_view')
    stored = 'localStorage.getItem("audience-consent")'
    agreement = b.evaluate(stored)
    assert json.loads(agreement)['choice'] == 'accepted'
    with measured_second_tab(b) as second:
        b.call('Page.bringToFront')
        tags = b.tag_requests
        commands = len(b.commands)
        b.evaluate("""Storage.prototype.setItem = () => {
            window.stoppedBeforeWrite = !document.querySelector('iframe');
            throw new DOMException('write blocked', 'QuotaExceededError');
        }""")
        if removal_blocked:
            b.evaluate("""Storage.prototype.removeItem = () => { throw new DOMException('removal blocked', 'SecurityError'); }""")
        b.save_choice(False)
        assert b.evaluate('window.stoppedBeforeWrite')
        b.evaluate('document.dispatchEvent(new Event("turbo:load"))')
        b.settle()
        assert not b.evaluate('!!document.querySelector("iframe")')
        assert (b.tag_requests, len(b.commands)) == (tags, commands)
        notice = b.evaluate('document.querySelector("[data-analytics-status]").innerText')
        if removal_blocked:
            assert b.evaluate(stored) == second.evaluate(stored) == agreement
            assert second.evaluate('!!document.querySelector("iframe")')
            assert all(part in notice for part in ('retrait n’a pas pu être mémorisé', 'cet onglet', 'autre onglet', 'après rechargement')), notice
            checks.append('withdrawal with failed write and removal: old agreement still readable, current tab stopped, persistence warning visible')
        else:
            assert b.evaluate(stored) is None and second.evaluate(stored) is None
            second.wait('!document.querySelector("iframe")')
            assert not second.analytics_cookies()
            assert 'choix sera redemandé' in notice, notice
            b.evaluate('window.beforeWithdrawalReload = true')
            b.call('Page.reload', {'ignoreCache': True})
            b.wait('!window.beforeWithdrawalReload && document.querySelector("dialog:modal")?.dataset.view === "welcome"')
            b.settle()
            assert b.evaluate(stored) is None and not b.evaluate('!!document.querySelector("iframe")')
            assert (b.tag_requests, len(b.commands)) == (tags, commands)
            checks.append('withdrawal with failed write and successful removal: both tabs stopped, full reload requests new consent without loading GA4')


def check_focused_title(b, title_id):
    assert b.evaluate(f'''(() => {{
        const title = document.activeElement;
        const dialog = title.closest("dialog:modal");
        return title.id === "{title_id}" && title.tabIndex === -1
            && dialog?.getAttribute("aria-labelledby") === title.id
            && getComputedStyle(title).outlineStyle === "none"
            && getComputedStyle(title).boxShadow === "none";
    }})()''')


def check_layout(b, checks):
    # Consent controls: actual keyboard activation, identical buttons, mobile and both themes.
    for width, height in [(1365,900),(390,844),(320,568)]:
        b.call('Emulation.setDeviceMetricsOverride', {'width':width,'height':height,'deviceScaleFactor':1,'mobile':width < 500})
        for theme in ['light','dark']:
            # Capture a fresh pointer visit, then exercise the keyboard on the same dialog.
            for kind in ('mousePressed', 'mouseReleased'):
                b.call('Input.dispatchMouseEvent', {'type':kind, 'x':2, 'y':2, 'button':'left', 'clickCount':1})
            b.reset()
            b.evaluate(f'document.documentElement.dataset.bsTheme = {json.dumps(theme)}')
            assert b.evaluate('document.documentElement.scrollWidth <= innerWidth')
            sizes = b.evaluate('Array.from(document.querySelectorAll("[data-analytics-choice]")).map(el => ({w:el.offsetWidth,h:el.offsetHeight,color:getComputedStyle(el).color,bg:getComputedStyle(el).backgroundColor}))')
            assert sizes[0] == sizes[1] and sizes[0]['h'] >= 44, sizes
            check_focused_title(b, 'analytics-welcome-title')
            b.capture(f'consent-{width}-{theme}.png')
            b.key('Tab', 9)
            assert b.evaluate('''(() => {
                const button = document.activeElement;
                const style = getComputedStyle(button);
                return button.matches('[data-analytics-choice=refused]:focus-visible')
                    && style.outlineStyle === 'solid' && parseFloat(style.outlineWidth) >= 2;
            })()''')
            b.capture(f'consent-tab-{width}-{theme}.png')
            b.key('Tab', 9, modifiers=8)  # CDP Shift modifier
            assert b.evaluate('document.activeElement.matches("[data-analytics-customize]")')
            b.key('Enter', 13)
            check_focused_title(b, 'analytics-detail-title')
            b.capture(f'preferences-{width}-{theme}.png')
            for _ in range(7):
                b.key('Tab', 9)
                assert b.evaluate('document.activeElement.closest("dialog") !== null')
            b.key('Escape', 27)
            focus = b.evaluate('({view:document.querySelector("dialog").dataset.view, open:document.querySelector("dialog").open, active:document.activeElement.outerHTML.slice(0,200)})')
            assert b.evaluate('document.activeElement.matches("[data-analytics-customize]")'), (width, theme, focus)
        if width == 320:
            b.evaluate('document.documentElement.style.fontSize = "200%"')
            assert b.evaluate('document.querySelector("dialog").scrollWidth <= document.querySelector("dialog").clientWidth')
            for selector in ('[data-analytics-choice=refused]','[data-analytics-choice=accepted]','[data-analytics-customize]'):
                assert b.evaluate(f'''(() => {{
                    const el = document.querySelector("{selector}");
                    el.focus();
                    const rect = el.getBoundingClientRect();
                    return el.contains(document.elementFromPoint(rect.x + rect.width/2, rect.y + rect.height/2));
                }})()''')
            b.evaluate('document.documentElement.style.fontSize = ""')
        b.evaluate('document.querySelector("[data-analytics-choice=refused]").focus()')
        b.key('Tab', 9)
        assert b.evaluate('document.activeElement.dataset.analyticsChoice') == 'accepted'
        b.key('Enter', 13)
        b.settle()
        assert b.evaluate('JSON.parse(localStorage.getItem("audience-consent")).choice') == 'accepted'
        b.evaluate('document.documentElement.dataset.bsTheme = "light"')
        b.capture(f'manage-{width}-light.png')
        assert b.evaluate('document.activeElement.hasAttribute("data-analytics-manage")')
    checks.append('light/dark at 320, 390 and 1365px: focused dialog titles without outline; first Tab visibly focuses refusal; Shift+Tab, Enter, Escape and opener focus verified')


def hit_test(b, selector):
    point = b.evaluate(f'''(() => {{
        const el = document.querySelector({json.dumps(selector)});
        el.scrollIntoView({{block:"center", behavior:"instant"}});
        const rect = el.getBoundingClientRect();
        const x = rect.x + rect.width/2, y = rect.y + rect.height/2;
        return {{x, y, reachable:el.contains(document.elementFromPoint(x,y))}};
    }})()''')
    assert point.pop('reachable'), (selector, point)
    return point


def click_control(b, selector):
    point = hit_test(b, selector)
    for kind in ('mousePressed', 'mouseReleased'):
        b.call('Input.dispatchMouseEvent', {'type':kind, **point, 'button':'left', 'clickCount':1})


def check_booking(b, checks, origin):
    b.call('Network.setCookie', {'name':'analytics_test_user','value':'yes','url':origin,'path':'/'})
    header_dates = 'Array.from(document.querySelectorAll("#calendar .fc-col-header-cell[data-date]"), el => el.dataset.date)'
    start_input = """document.querySelector('input[name$="[startAt]"]').value"""
    for width, height in ((320,568),(390,844),(1365,900)):
        b.call('Emulation.setDeviceMetricsOverride', {'width':width,'height':height,'deviceScaleFactor':1,'mobile':width<500})
        b.go('/rendez-vous/type/1/form')
        b.wait(f'{header_dates}.length > 0')
        assert b.evaluate(start_input) == '', width
        first_day = date.fromisoformat(b.evaluate(f'{header_dates}[0]'))
        next_monday = first_day + timedelta(days=7-first_day.weekday())
        following_monday = next_monday + timedelta(weeks=1)
        click_control(b, '#calendar .fc-next-button')
        b.wait(f'{header_dates}.includes("{next_monday}")')
        displayed = b.evaluate(header_dates)
        assert all(next_monday <= date.fromisoformat(day) < following_monday for day in displayed), (width, displayed)

        # Wait for the new week's slots, even if the previous list is still on screen.
        # The API supplies RFC3339 timestamps with the Europe/Paris offset.
        slot_selector = ', '.join(f'.fc-slot-btn[data-start-tz^="{day}T"]' for day in displayed)
        b.wait(f'!!document.querySelector({json.dumps(slot_selector)})')
        timestamp = b.evaluate(f'document.querySelector({json.dumps(slot_selector)}).dataset.startTz')
        expected = b.evaluate(f'''(() => {{
            const parts = new Intl.DateTimeFormat("fr-FR", {{
                timeZone:"Europe/Paris", hourCycle:"h23", year:"numeric", month:"2-digit",
                day:"2-digit", hour:"2-digit", minute:"2-digit"
            }}).formatToParts(new Date({json.dumps(timestamp)}));
            const p = Object.fromEntries(parts.map(part => [part.type, part.value]));
            return p.year + "-" + p.month + "-" + p.day + "T" + p.hour + ":" + p.minute;
        }})()''')
        assert expected[:10] in displayed, (width, expected, displayed)
        assert b.evaluate(start_input) == '', width
        click_control(b, f'.fc-slot-btn[data-start-tz="{timestamp}"]')
        b.wait(f'{start_input} === {json.dumps(expected)}')
        hit_test(b, 'form[data-controller~="ajax-form"] button[type=submit]')
        checks.append(f'{width}px: blank startAt; next week {next_monday}; clicked {timestamp}; form startAt {expected} Europe/Paris; confirmation reachable')
