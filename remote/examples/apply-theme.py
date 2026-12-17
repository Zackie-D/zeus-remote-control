import os, json, shutil, datetime, uuid
from pathlib import Path
from configobj import ConfigObj
from gi.repository import Gio, GLib

os.umask(0o077)
home = Path.home()
cfg = home / ".config/terminator/config"
s = json.loads((Path(__file__).parent / "iterm-style.json").read_text())
font = "DejaVu Sans Mono " + str(s["size"])
backup = (
    home
    / ".local/share/zeus-remote"
    / ("terminal-original-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
)
backup.mkdir()
shutil.copy2(cfg, backup / "terminator.ini")
t = ConfigObj(str(cfg), encoding="utf-8", interpolation=False)
pr = t["profiles"]["default"]
pr.pop("cursor_color", None)
pr.update(
    dict(
        use_system_font=False,
        font=font,
        foreground_color=s["fg"],
        background_color=s["bg"],
        background_type="transparent",
        background_darkness=round(1.0 - s["alpha"], 5),
        palette=":".join(s["palette"]),
        cursor_shape="block",
        cursor_blink=s["blink"],
        cursor_color_default=False,
        cursor_fg_color=s["ctext"],
        cursor_bg_color=s["cursor"],
        scrollback_infinite=s["infinite"],
        allow_bold=s["boldfont"],
        bold_is_bright=s["bright"],
        cell_height=s["spacing"],
        cell_width=s["letter"],
        use_theme_colors=False,
        visible_bell=s["visual"],
        audible_bell=s["audible"],
        scroll_on_output=False,
        scroll_on_keystroke=True,
    )
)
t["keybindings"].update(
    {
        "next_tab": "<Control>Tab",
        "prev_tab": "<Shift><Control>Tab",
        "cycle_next": "<Control>Page_Down",
        "cycle_prev": "<Shift><Control>Page_Up",
    }
)
t.filename = str(backup / "terminator-new.ini")
t.write()
assert ConfigObj(t.filename, encoding="utf-8", interpolation=False)["profiles"][
    "default"
]["palette"] == ":".join(s["palette"])


def gs(name, location=None):
    return (
        Gio.Settings.new_with_path("org.gnome.Terminal." + name, location)
        if location
        else Gio.Settings.new("org.gnome.Terminal." + name)
    )


root = "/org/gnome/terminal/legacy/"
ls = gs("ProfilesList")
uid = ls.get_string("default")
saved = ls.get_strv("list")
new = str(uuid.uuid4())
oldprofile = gs("Legacy.Profile", root + "profiles:/:" + uid + "/")
profile = gs("Legacy.Profile", root + "profiles:/:" + new + "/")
bindings = gs("Legacy.Keybindings", root + "keybindings/")
keys = ["next-tab", "prev-tab"]
orig = {k: bindings.get_string(k) for k in keys}
(backup / "before.json").write_text(
    json.dumps(dict(default=uid, created=new, bindings=orig), indent=2)
)
gn = {
    "visible-name": "Zeus · iTerm2",
    "use-system-font": False,
    "font": font,
    "use-theme-colors": False,
    "foreground-color": s["fg"],
    "background-color": s["bg"],
    "highlight-colors-set": True,
    "highlight-background-color": s["selected"],
    "highlight-foreground-color": s["stext"],
    "cursor-colors-set": True,
    "cursor-background-color": s["cursor"],
    "cursor-foreground-color": s["ctext"],
    "cursor-shape": "block",
    "cursor-blink-mode": "on" if s["blink"] else "off",
    "default-size-columns": s["width"],
    "default-size-rows": s["height"],
    "scrollback-unlimited": s["infinite"],
    "cell-width-scale": s["letter"],
    "cell-height-scale": s["spacing"],
    "palette": s["palette"],
    "use-theme-transparency": False,
    "use-transparent-background": True,
    "background-transparency-percent": round(100 * s["alpha"]),
    "bold-color-same-as-fg": False,
    "bold-color": s["bold"],
    "bold-is-bright": s["bright"],
    "audible-bell": s["audible"],
    "scroll-on-keystroke": True,
    "scroll-on-output": False,
}
profile.delay()
for name in oldprofile.props.settings_schema.list_keys():
    if name in gn:
        continue
    val = oldprofile.get_user_value(name)
    if val is not None:
        assert profile.set_value(name, val)
for k, v in gn.items():
    kind = profile.get_value(k).get_type_string()
    val = GLib.Variant(kind, v)
    assert profile.props.settings_schema.get_key(k).range_check(val), k
    assert profile.set_value(k, val), k
profile.apply()
ls.delay()
assert ls.set_strv("list", saved + [new])
assert ls.set_string("default", new)
ls.apply()
for k, v in zip(keys, ["<Control>Tab", "<Control><Shift>Tab"]):
    assert bindings.set_string(k, v)
Gio.Settings.sync()
tmp = cfg.with_name("config.zeus-new")
shutil.copy2(t.filename, tmp)
os.replace(tmp, cfg)
print(
    "Verified profile",
    ls.get_string("default") == new,
    profile.get_string("visible-name"),
    profile.get_string("font"),
    profile.get_int("background-transparency-percent"),
    len(profile.get_strv("palette")),
)
print(backup)
