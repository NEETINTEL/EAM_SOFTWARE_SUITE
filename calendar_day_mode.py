"""Day mode for output/messages_calendar_2022_2026.html.

The calendar keeps its own dark stylesheet and language button; this adds a light palette under
html[data-theme="light"], a ☀ / ☾ button beside the language button, and the A / D keys, sharing the other pages'
saved choice (localStorage `hfgcs-theme`, else the system setting). eam_messages_calendar_.py runs apply() before
it writes; to patch an already-built page without rebuilding its data:

    python3 calendar_day_mode.py output/messages_calendar_2022_2026.html
"""
import sys

MARK = '<!-- calendar day mode -->'

HEAD = '''<script>(function(){var t=null;try{t=localStorage.getItem('hfgcs-theme');}catch(e){}
document.documentElement.setAttribute('data-theme',t||(window.matchMedia&&matchMedia('(prefers-color-scheme: light)').matches?'light':'dark'));})();</script>
'''

# every rule below is scoped to html[data-theme="light"] (written as "L " and expanded)
LIGHT = r'''
L { color-scheme: light; }
L body { background-color: #f3f5f7; color: #17202a; }
L .sidebar { background-color: #f3f5f7; border-right-color: #2a333d; }
L .sidebar h2 { color: #17202a; border-bottom-color: #2a333d; }
L .sidebar-top { border-bottom-color: #d6dce2; }
L .sidebar-top a { color: #17202a; }
L .control-section h3 { color: #5f6b77; }
L .year-tab { background: #ffffff; color: #4b5765; border-color: #d6dce2; border-bottom-color: #2a333d; }
L .year-tab:hover { background: #e9edf1; color: #17202a; }
L .year-tab.active { background: #17202a; color: #ffffff; border-color: #17202a; }
L .length-grid { background-color: #f9fafb; border-color: #d6dce2; }
L .checkbox-item { background-color: #ffffff; border-color: #d6dce2; }
L .checkbox-item:hover { background-color: #eef1f4; border-color: #2a333d; }
L .group-indicator { border-color: #5f6b77; }
L .month { background-color: #ffffff; border-color: #d6dce2; }
L .month-name { color: #17202a; border-bottom-color: #e1e6eb; }
L .day-header { color: #5f6b77; }
L .week-num, L .wk-header { color: #8a95a0; }
L .day { background: #e9edf1; border-color: #d6dce2; }
L .day:hover { background: #dfe4ea; border-color: #2a333d; }
L .day.void, L .day.void:hover { background: transparent; }
L .day-number { color: #2a333d; }
L .day.partial { background-color: transparent; border-color: #c5cdd5; }
L .day.partial .day-number { color: #8a95a0; }
L .day.unmonitored { background-color: transparent; border-color: transparent; }
L .day.unmonitored .day-number { color: #c3cad1; }
L body.show-sky .day.skymaster { background-color: rgba(200,40,40,0.30); border-color: #c62828; }
L body.show-sky .day.skymaster.empty { background-color: rgba(200,40,40,0.22); }
L body.show-sky .day.skymaster:hover { background-color: rgba(200,40,40,0.40); border-color: #8e1212; }
L body.show-fake .day.fakemaster { background-color: rgba(230,120,20,0.34); border-color: #cf6405; }
L body.show-fake .day.fakemaster.empty { background-color: rgba(230,120,20,0.24); }
L body.show-fake .day.fakemaster:hover { background-color: rgba(230,120,20,0.46); border-color: #9a4a02; }
L .day.hidden { background-color: transparent; border-color: #e3e8ec; }
L .day.hidden .day-number { color: #9aa3ad; }
L .day.hidden .group-bars { opacity: 0.22; }
L .day.has-video:hover { filter: drop-shadow(0 0 5px rgba(23,32,42,0.35)); }
L .day.multi-length { border-color: #0e8f9b; background: rgba(14,143,155,0.16); }
L .day.multi-length:hover { border-color: #0a6f78; }
L .tooltip { background-color: #ffffff; border-color: #2a333d; box-shadow: 0 6px 22px rgba(23,32,42,0.16); }
L .tooltip h4, L .vid-src { color: #17202a; }
L .tooltip-section { border-bottom-color: #e1e6eb; }
L .tooltip-section:last-child, L .tooltip-section.vid-section { border-bottom: none; }
L .vid-title { color: #4b5765; }
L .vid-thumb { background: #eef1f4; border-color: #d6dce2; }
L .group-meta dt, L .group-meta .qty { color: #6b7683; }
L .group-meta dd { color: #2a333d; }
L .quick-btn { background-color: #ffffff; color: #5f6b77; border-color: #c5cdd5; }
L .quick-btn:hover { background-color: #eef1f4; color: #17202a; border-color: #2a333d; }
L .mode-btn { color: #4b5765; }
L .mode-btn.all-mode { background-color: #e5edfa; color: #2d4d7a; border-color: #9fb4d6; }
L .mode-btn.all-mode:hover { background-color: #d8e4f7; color: #1f3a60; border-color: #6a82b0; }
L .legend-item { color: #4b5765; }
L .legend-item.toggle:hover, L .legend-item.toggle.active::after { color: #17202a; }
L .legend-item.toggle::after { color: #9aa3ad; }
L .legend-swatch { border-color: #c5cdd5; }
L .sw-normal { background: #e9edf1; border-color: #d6dce2; }
L .sw-unconf { background: transparent; border-color: #b4bec8; }
L .sw-empty { background: transparent; border-color: #e3e8ec; }
L .sw-sky { background: rgba(200,40,40,0.28); border-color: #d93232; }
L .sw-fake { background: rgba(230,120,20,0.30); border-color: #d96c0a; }
L .sw-viol { background: rgba(255,77,77,0.30); border-color: #d93232; }
L .gen-footer { color: #8a95a0; }
L .lang-btn, L .theme-btn { background: #ffffff; border-color: #c5cdd5; color: #17202a; }
L .lang-btn:hover, L .theme-btn:hover { background: #eef1f4; border-color: #2a333d; }
/* the group colors, deepened where the night shade is too pale on white (inline styles, so by their value) */
L .group-bar[style*="#ffff00"], L .group-indicator[style*="#ffff00"] { background: #d9b200 !important; }
L .group-bar[style*="#ffa500"], L .group-indicator[style*="#ffa500"] { background: #ee8e00 !important; }
L .group-bar[style*="#2ecc71"], L .group-indicator[style*="#2ecc71"] { background: #1fae5b !important; }
L .tooltip span[style*="#ffff00"] { color: #b39200 !important; }
L .tooltip span[style*="#ffa500"] { color: #d57f00 !important; }
L .tooltip span[style*="#2ecc71"] { color: #178a48 !important; }
L .tooltip-section[style*="#ff6060"], L .tooltip-section[style*="#ff4d4d"] { color: #c62828 !important; }
L .tooltip-section[style*="#ff8c1a"] { color: #b85a05 !important; }
L .tooltip div[style*="#888"], L .tooltip div[style*="#777"], L .tooltip div[style*="#666"] { color: #6b7683 !important; }
@media (max-width: 768px) { L .sidebar { border-bottom-color: #2a333d; } }
'''

BASE = r'''
.theme-btn { display: inline-grid; align-items: center; justify-items: center; padding: 3px 9px; background: #141414;
  border: 1px solid #333; color: #dcdcdc; cursor: pointer; font: 600 1em 'IBM Plex Mono', monospace; }
.theme-btn:hover { background: #1e1e1e; border-color: #dcdcdc; }
.theme-btn > span { grid-area: 1 / 1; line-height: 1; }
.theme-btn .tb-moon, html[data-theme="light"] .theme-btn .tb-sun { visibility: hidden; }
html[data-theme="light"] .theme-btn .tb-moon { visibility: visible; }
'''


def _css():
    out = []
    for line in LIGHT.strip().split('\n'):
        if line.startswith('/*'):
            out.append(line)
            continue
        out.append(line.replace('L ', 'html[data-theme="light"] '))
    return '<style>' + BASE + '\n'.join(out) + '\n</style>\n'


BUTTON = ('<button type="button" class="theme-btn" aria-label="Light or dark mode">'
          '<span class="tb-sun">☀</span><span class="tb-moon">☾</span></button>')

JS = r'''<script>
// day / night, as on the other pages: the button or A / D; the choice is shared (hfgcs-theme)
(function () {
  var d = document.documentElement, b = document.querySelector('.theme-btn');
  function paint() {
    var light = d.getAttribute('data-theme') === 'light', j = document.body.classList.contains('show-jp');
    b.title = j ? (light ? 'ダークモード' : 'ライトモード') : (light ? 'Dark mode' : 'Light mode');
  }
  b.addEventListener('click', function () {
    var n = d.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
    d.setAttribute('data-theme', n); try { localStorage.setItem('hfgcs-theme', n); } catch (e) {} paint();
  });
  b.addEventListener('mouseenter', paint);
  document.addEventListener('keydown', function (e) {
    if (e.defaultPrevented || e.repeat || e.isComposing || e.ctrlKey || e.metaKey || e.altKey) return;
    var t = e.target;
    if (t && (t.tagName === 'INPUT' || t.tagName === 'SELECT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
    var k = (e.key || '').toLowerCase();
    if (k === 'a' || k === 'd') { e.preventDefault(); b.click(); }
  });
  if (window.matchMedia) matchMedia('(prefers-color-scheme: light)').addEventListener('change', function (e) {
    var s = null; try { s = localStorage.getItem('hfgcs-theme'); } catch (x) {}
    if (!s) { d.setAttribute('data-theme', e.matches ? 'light' : 'dark'); paint(); }
  });
  paint();
})();
</script>
'''


def apply(html):
    """The page with day mode added; a page that already has it comes back unchanged."""
    if MARK in html:
        return html
    anchor = '<span class="lb-to-en">EN</span></button>'
    assert html.count(anchor) == 1 and html.count('</head>') == 1 and html.count('</body>') == 1, 'calendar layout changed'
    html = html.replace('</head>', MARK + '\n' + HEAD + _css() + '</head>', 1)
    html = html.replace(anchor, anchor + '\n                    ' + BUTTON, 1)
    return html.replace('</body>', JS + '</body>', 1)


if __name__ == '__main__':
    for p in sys.argv[1:]:
        with open(p, encoding='utf-8') as f:
            s = f.read()
        out = apply(s)
        with open(p, 'w', encoding='utf-8') as f:
            f.write(out)
        print('unchanged' if out == s else 'added day mode', p, len(out) - len(s), 'bytes')
