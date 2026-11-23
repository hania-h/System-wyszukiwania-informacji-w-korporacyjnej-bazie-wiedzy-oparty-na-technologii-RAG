"""Wykresy z wyników testów (eval/wyniki/*.csv) do eval/wyniki/wykresy/ jako PDF (do pracy) i PNG.

Bez Pythona na komputerze (z folderu projektu, PowerShell):
    docker run --rm -v "${PWD}/eval:/eval" python:3.12-slim sh -c "pip install -q matplotlib && python /eval/wykresy.py"
Z Pythonem:
    pip install matplotlib
    python eval/wykresy.py

Rysuje tylko te wykresy, dla których są już wyniki.
"""
import csv
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

DIR = Path(__file__).resolve().parent / "wyniki"
OUT = DIR / "wykresy"

# Paleta kategoryczna (stała kolejność, sprawdzona pod kątem daltonizmu) i kolory tekstu
C = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6"]
INK, INK2, GRID = "#0b0b0b", "#52514e", "#e4e3df"

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 10, "axes.titlesize": 11,
    "axes.edgecolor": INK2, "axes.labelcolor": INK, "text.color": INK,
    "xtick.color": INK2, "ytick.color": INK2, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True,
    "legend.frameon": False, "figure.dpi": 150, "savefig.bbox": "tight",
})
COMMA = FuncFormatter(lambda v, _: f"{v:g}".replace(".", ","))

# Tytuły wykresów. W pracy z \caption{...} pod rysunkiem można je wyłączyć: TYTULY = {}
TYTULY = {
    "rerank_rozklad": "Rozkład wyników rerankera",
    "trafnosc_hit_k": "Trafność wyszukiwania fragmentów",
    "pytania_bez_pokrycia": "Odpowiedzi na pytania bez pokrycia w dokumentach",
    "pamiec_uslugi": "Zużycie pamięci przez usługi",
    "skalowanie_workerow": "Skalowanie workerów ekstrakcji",
}


def num(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def rows(name):
    p = DIR / name
    if not p.exists():
        return []
    with p.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f, delimiter=";"))


def save(fig, name, title=None):
    title = title or TYTULY.get(name)
    if title:
        fig.axes[0].set_title(title, loc="left", fontsize=11, fontweight="bold", pad=12)
    OUT.mkdir(parents=True, exist_ok=True)
    for ext in ("pdf", "png"):
        fig.savefig(OUT / f"{name}.{ext}")
    plt.close(fig)
    print(f"  {name}.pdf / .png")


def solid_legend(leg):
    """Kwadraty legendy bez białej obwódki (obwódka służy tylko jako odstęp między segmentami)."""
    for h in getattr(leg, "legend_handles", None) or getattr(leg, "legendHandles", []):
        h.set_edgecolor("none")


def pl(v, digits=1):
    return f"{v:.{digits}f}".replace(".", ",")


# ------------------------------------------------------------------ 1. rozkład wyników rerankera
def chart_rerank():
    data = rows("wyszukiwanie.csv")
    if not data:
        return
    progi = json.loads((DIR / "progi.json").read_text(encoding="utf-8")) if (DIR / "progi.json").exists() else {}
    good = [(num(r["x"]), num(r["rerank_oczekiwany"])) for r in data if r["grupa"] == "trafne"]
    bad = [(num(r["x"]), num(r["rerank_max"])) for r in data if r["grupa"] == "brak"]
    good = [p for p in good if p[1] is not None]
    bad = [p for p in bad if p[1] is not None]
    fig, ax = plt.subplots(figsize=(6.4, 3.8))
    if good:
        ax.scatter(*zip(*good), s=42, color=C[0], edgecolor="white", linewidth=1, zorder=3,
                   label="właściwy fragment (pytania z odpowiedzią)")
    if bad:
        ax.scatter(*zip(*bad), s=42, color=C[1], marker="D", edgecolor="white", linewidth=1, zorder=3,
                   label="najlepszy fragment (pytania spoza dokumentów)")
    if "prog_rerank" in progi:
        t = progi["prog_rerank"]
        ax.axhline(t, color=INK2, linestyle="--", linewidth=1.2, zorder=2)
        ax.annotate(f"próg odcięcia: {pl(t, 2)}", xy=(2.45, t), xytext=(0, 4), textcoords="offset points",
                    ha="right", va="bottom", fontsize=9, color=INK2)
    ax.set_xlim(0.5, 2.5)
    ax.set_xticks([1, 2], ["pytania z odpowiedzią", "pytania spoza dokumentów"])
    ax.grid(axis="x", visible=False)
    ax.yaxis.set_major_formatter(COMMA)
    ax.set_ylabel(f"wynik rerankera ({progi.get('model_rerank', '')})")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=1, fontsize=9)
    save(fig, "rerank_rozklad")


# ------------------------------------------------------------------ 2. trafność wyszukiwania (Hit@k)
def chart_hits():
    data = rows("trafnosc_k.csv")
    if not data:
        return
    k = [int(r["k"]) for r in data]
    p = [num(r["procent"]) for r in data]
    fig, ax = plt.subplots(figsize=(5.6, 3.4))
    bars = ax.bar(k, p, width=0.55, color=C[0], edgecolor="white", linewidth=2)
    for b, v in zip(bars, p):
        ax.annotate(f"{pl(v)}%", (b.get_x() + b.get_width() / 2, v), xytext=(0, 3),
                    textcoords="offset points", ha="center", fontsize=9, color=INK)
    ax.set_ylim(0, 105)
    ax.set_xticks(k)
    ax.grid(axis="x", visible=False)
    ax.set_xlabel("liczba pierwszych źródeł k")
    ax.set_ylabel("pytania z właściwym fragmentem [%]")
    save(fig, "trafnosc_hit_k")


# ------------------------------------------------------------------ 3. pytania bez pokrycia w dokumentach
def chart_unanswerable():
    data = rows("odpowiedzi_podsumowanie.csv")
    if not data:
        return
    cats = [("zablokowane", "zablokowane progiem"), ("odmowa", "odmowa modelu"),
            ("odpowiedz", "odpowiedź modelu"), ("blad", "błąd")]
    labels = [r["etykieta"] for r in data]
    fig, ax = plt.subplots(figsize=(6.4, 0.9 + 0.55 * len(data)))
    left = [0.0] * len(data)
    for (key, name), color in zip(cats, C):
        vals = [num(r[key]) or 0 for r in data]
        if not any(vals):
            continue
        ax.barh(labels, vals, left=left, height=0.5, color=color, edgecolor="white", linewidth=2, label=name)
        for i, v in enumerate(vals):
            if v >= 8:
                ax.text(left[i] + v / 2, i, f"{pl(v, 0)}%", ha="center", va="center", fontsize=9, color="white")
        left = [a + b for a, b in zip(left, vals)]
    ax.set_xlim(0, 100)
    ax.invert_yaxis()
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("Odsetek pytań  [%]")
    solid_legend(ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.3), ncol=4, fontsize=9))
    save(fig, "pytania_bez_pokrycia")


# ------------------------------------------------------------------ 4. zużycie pamięci
def chart_memory():
    data = rows("pamiec_podsumowanie.csv")
    if not data:
        return
    services = [("api", "API"), ("worker_extract", "worker ekstrakcji"), ("worker_embed", "worker indeksowania"),
                ("db", "PostgreSQL"), ("redis", "Redis"), ("frontend", "frontend"), ("ollama", "Ollama")]
    labels = [r["etykieta"] for r in data]
    fig, ax = plt.subplots(figsize=(6.4, 4.0))
    bottom = [0.0] * len(data)
    for (key, name), color in zip(services, C):
        vals = [num(r.get(key)) or 0 for r in data]
        if not any(vals):
            continue
        ax.bar(labels, vals, bottom=bottom, width=0.55, color=color, edgecolor="white", linewidth=2, label=name)
        bottom = [a + b for a, b in zip(bottom, vals)]
    for i, total in enumerate(bottom):
        ax.annotate(f"{pl(total / 1024, 2)} GiB", (i, total), xytext=(0, 3), textcoords="offset points",
                    ha="center", fontsize=9, color=INK)
    ax.set_ylim(0, max(bottom) * 1.12)
    ax.grid(axis="x", visible=False)
    ax.set_ylabel("pamięć [MiB]")
    handles, names = ax.get_legend_handles_labels()
    solid_legend(ax.legend(handles[::-1], names[::-1], loc="upper left", bbox_to_anchor=(1.01, 1), fontsize=9))
    save(fig, "pamiec_uslugi")


# ------------------------------------------------------------------ 5. skalowanie workerów
def chart_scaling():
    data = sorted(rows("skalowanie.csv"), key=lambda r: int(r["workery"]))
    if not data:
        return
    w = [int(r["workery"]) for r in data]
    fig, ax = plt.subplots(figsize=(5.6, 3.6))
    for key, name, color, marker in (("ekstrakcja_s", "ekstrakcja wszystkich dokumentów", C[0], "o"),
                                     ("calosc_s", "pełne przetworzenie (z indeksowaniem)", C[1], "s")):
        vals = [num(r[key]) for r in data]
        ax.plot(w, vals, color=color, linewidth=2, marker=marker, markersize=7,
                markeredgecolor="white", markeredgewidth=1.5, label=name)
        ax.annotate(f"{pl(vals[-1], 0)} s", (w[-1], vals[-1]), xytext=(6, 0), textcoords="offset points",
                    va="center", fontsize=9, color=INK)
    ax.set_xticks(w)
    ax.set_ylim(0, None)
    ax.set_xlim(min(w) - 0.3, max(w) + 0.5)
    ax.set_xlabel("liczba workerów ekstrakcji")
    ax.set_ylabel("czas [s]")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.18), ncol=1, fontsize=9)
    n = data[0].get("dokumentow")
    save(fig, "skalowanie_workerow", f"Skalowanie workerów ekstrakcji ({n} dokumentów)" if n else None)


if __name__ == "__main__":
    print(f"Wyniki: {DIR}")
    for chart in (chart_rerank, chart_hits, chart_unanswerable, chart_memory, chart_scaling):
        chart()
    print(f"Wykresy: {OUT}")