"""Effects catalogue for the Effects panel.

Adding a new effect:
  1. its DSP in audio_engine.Deck: an on/off attribute `fx_<key>`, its parameters
     (normalised 0..1) and the processing in the render loop;
  2. one EffectDef here (name, category, parameters with label, default and how the
     0..1 value reads to the user).
The panel (fxrack.py) builds the selector menu, the knobs and the settings from this.
"""
from dataclasses import dataclass, field
from typing import Callable

LANGS = ("Español", "English", "Français", "German")


def _t(es: str, en: str, fr: str | None = None, de: str | None = None) -> dict:
    return {"Español": es, "English": en, "Français": fr or en, "German": de or en}


def tr(texts: dict, lang_name: str | None) -> str:
    return texts.get(lang_name or "Español", texts["Español"])


@dataclass(frozen=True)
class ParamDef:
    attr: str                         # Deck attribute (0..1)
    label: dict                       # short knob label per language
    default: float
    fmt: Callable[[float], str] = lambda v: f"{int(round(v * 100))}%"


@dataclass(frozen=True)
class EffectDef:
    key: str                          # Deck attribute fx_<key>
    name: str                         # shown on the unit (same in every language)
    category: str                     # key of CATEGORIES
    params: tuple = field(default_factory=tuple)
    help: dict = field(default_factory=dict)
    ui: str = "standard"              # "standard" (pad + knobs) or "stems" (4 part buttons)


CATEGORIES = {
    "filter": _t("Filtros", "Filters", "Filtres", "Filter"),
    "mod": _t("Modulación", "Modulation", "Modulation", "Modulation"),
    "time": _t("Eco y loops", "Echo & loops", "Écho et boucles", "Echo & Loops"),
    "speed": _t("Velocidad", "Speed", "Vitesse", "Tempo"),
    "stems": _t("Stems", "Stems", "Stems", "Stems"),
}


def _beats(v: float) -> str:
    b = 0.25 + v * 1.75
    for frac, txt in ((0.25, "1/4"), (0.5, "1/2"), (0.75, "3/4"), (1.0, "1"), (1.5, "1½"), (2.0, "2")):
        if abs(b - frac) < 0.07:
            return txt + " b"
    return f"{b:.2f} b"


def _echo_time(v: float) -> str:
    return ("1/4", "1/2", "3/4", "1")[min(3, int(min(v, 0.999) * 4))] + " b"


def _pick_txt(seq, v):
    return seq[min(len(seq) - 1, int(min(v, 0.999) * len(seq)))]


def _cutoff(v: float) -> str:
    if abs(v - 0.5) < 0.02:
        return "—"
    return f"LP {int((0.5 - v) * 200)}%" if v < 0.5 else f"HP {int((v - 0.5) * 200)}%"


EFFECT_LIST = [
    EffectDef("filter", "Filter", "filter", (
        ParamDef("fx_filter_cutoff", _t("Corte", "Cutoff", "Coupure", "Cutoff"), 0.25, _cutoff),
        ParamDef("fx_filter_reso", _t("Reson.", "Reso", "Réso", "Reso"), 0.4),
    ), _t("Filtro paso bajo (izquierda) o paso alto (derecha)", "Low-pass (left) or high-pass (right) filter",
          "Filtre passe-bas (gauche) ou passe-haut (droite)", "Tiefpass (links) oder Hochpass (rechts)")),
    EffectDef("flanger", "Flanger", "mod", (
        ParamDef("fx_flanger_depth", _t("Prof.", "Depth", "Prof.", "Tiefe"), 0.6),
        ParamDef("fx_flanger_rate", _t("Veloc.", "Rate", "Vitesse", "Rate"), 0.3, lambda v: f"{0.1 + 1.9 * v:.1f} Hz"),
    ), _t("Barrido metálico", "Sweeping jet sound", "Balayage métallique", "Metallischer Sweep")),
    EffectDef("echo", "Echo", "time", (
        ParamDef("fx_echo_feedback", _t("Repet.", "Feedb.", "Répét.", "Feedb."), 0.45),
        ParamDef("fx_echo_time", _t("Tiempo", "Time", "Temps", "Zeit"), 0.5, _echo_time),
    ), _t("Eco a tempo (en beats)", "Echo in time (beats)", "Écho au tempo (temps)", "Echo im Takt (Beats)")),
    EffectDef("overloop", "Over-Loop", "time", (
        ParamDef("fx_overloop_len", _t("Long.", "Length", "Long.", "Länge"), 0.5, _beats),
        ParamDef("fx_overloop_mix", _t("Mezcla", "Mix", "Mix", "Mix"), 0.75),
    ), _t("Repite un trozo a tempo encima de la canción", "Repeats a beat-sized slice over the track",
          "Répète un fragment au tempo", "Wiederholt ein Stück im Takt")),
    EffectDef("brake", "Brake", "speed", (
        ParamDef("fx_brake_rate", _t("Duración", "Length", "Durée", "Dauer"), 0.5,
                 lambda v: f"{0.2 * 30.0 ** v:.1f} s"),
    ), _t("Para el plato como un vinilo", "Stops the deck like a turntable", "Arrête la platine comme un vinyle",
          "Stoppt wie ein Plattenspieler")),
    EffectDef("gate", "Gate", "mod", (
        ParamDef("fx_gate_rate", _t("Ritmo", "Rate", "Rythme", "Rate"), 0.4,
                 lambda v: _pick_txt(("1/8", "1/4", "1/2", "1"), v) + " b"),
        ParamDef("fx_gate_depth", _t("Prof.", "Depth", "Prof.", "Tiefe"), 0.8),
    ), _t("Corta el volumen a ritmo del beat (trans)", "Chops the volume in time with the beat (trans)",
          "Coupe le volume au rythme (trans)", "Zerhackt die Lautstärke im Takt")),
    EffectDef("phaser", "Phaser", "mod", (
        ParamDef("fx_phaser_depth", _t("Prof.", "Depth", "Prof.", "Tiefe"), 0.7),
        ParamDef("fx_phaser_rate", _t("Veloc.", "Rate", "Vitesse", "Rate"), 0.2, lambda v: f"{0.05 + 1.95 * v:.2f} Hz"),
    ), _t("Barrido suave y giratorio", "Soft swirling sweep", "Balayage tournant", "Weicher Dreh-Sweep")),
    EffectDef("crush", "Bitcrusher", "filter", (
        ParamDef("fx_crush_bits", _t("Bits", "Bits", "Bits", "Bits"), 0.6, lambda v: f"{16 - 12 * v:.0f} bits"),
        ParamDef("fx_crush_down", _t("Muestreo", "Rate", "Échant.", "Rate"), 0.3, lambda v: f"÷{1 + int(round(v * 15))}"),
    ), _t("Sonido de videojuego: menos bits y menos muestras", "Lo-fi: fewer bits and samples",
          "Lo-fi : moins de bits", "Lo-Fi: weniger Bits")),
    EffectDef("reverb", "Reverb", "time", (
        ParamDef("fx_reverb_size", _t("Tamaño", "Size", "Taille", "Größe"), 0.6),
        ParamDef("fx_reverb_mix", _t("Mezcla", "Mix", "Mix", "Mix"), 0.5),
    ), _t("Sala / eco ambiente; se apaga suavemente", "Room ambience; fades out smoothly",
          "Réverbération de salle", "Raumhall, klingt sanft aus")),
    EffectDef("roll", "Roll", "time", (
        ParamDef("fx_roll_len", _t("Long.", "Length", "Long.", "Länge"), 0.4,
                 lambda v: _pick_txt(("1/16", "1/8", "1/4", "1/2"), v) + " b"),
    ), _t("Repite un trocito mientras está activo; al quitarlo la canción sigue donde iría",
          "Repeats a tiny slice while on; switching off lands where the song would be",
          "Répète un fragment ; la chanson continue dessous", "Wiederholt ein Stück; der Song läuft weiter")),
    EffectDef("stems", "Stems", "stems", (), _t(
        "Partes de la canción (MELODÍA = el resto: teclados, guitarras, sintes...): "
        "clic quita/pone · clic derecho mantenido: solo esa parte",
        "Song parts: click mutes/unmutes · hold right-click: that part only",
        "Parties du morceau : clic coupe/remet · clic droit maintenu : solo",
        "Songteile: Klick stumm/an · Rechtsklick halten: nur dieser Teil"), ui="stems"),
]
EFFECTS: dict[str, EffectDef] = {e.key: e for e in EFFECT_LIST}
DEFAULT_SLOTS = ("brake", "flanger", "stems")
