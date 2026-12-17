from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass
from typing import Optional, Sequence

from sqlalchemy import func, select

from database.engine import DatabaseManager, load_default_veiculos
from database.models import VeiculoApelido, VeiculoCatalogo


@dataclass(frozen=True)
class VehicleResolution:
    resolved_name: str
    needs_choice: bool = False
    candidates: tuple[VeiculoCatalogo, ...] = ()


BRAND_PREFIXES = sorted(
    [
        "alfa romeo",
        "aston martin",
        "harley davidson",
        "mercedes amg",
        "mv agusta",
        "audi",
        "bentley",
        "bmw",
        "bugatti",
        "cadillac",
        "chevrolet",
        "dodge",
        "ferrari",
        "ford",
        "honda",
        "hyundai",
        "kawasaki",
        "koenigsegg",
        "lamborghini",
        "lexus",
        "mazda",
        "mclaren",
        "mercedes",
        "mitsubishi",
        "nissan",
        "porsche",
        "renault",
        "subaru",
        "suzuki",
        "tesla",
        "toyota",
        "triumph",
        "volkswagen",
        "volvo",
        "vw",
        "yamaha",
        # Marcas lore GTA V frequentemente digitadas com o modelo
        "annis",
        "benefactor",
        "bravado",
        "declasse",
        "dewbauchee",
        "dinka",
        "enus",
        "gallivanter",
        "grotti",
        "imponte",
        "invetero",
        "karin",
        "maibatsu",
        "nagasaki",
        "obey",
        "ocelot",
        "pegassi",
        "pfister",
        "principe",
        "progen",
        "shitzu",
        "truffade",
        "ubermacht",
        "vapid",
        "western",
    ],
    key=len,
    reverse=True,
)

# Sinônimos, abreviações e erros comuns de marcas/famílias no RP brasileiro
BRAND_SYNONYMS: dict[str, str] = {
    "lambo": "lamborghini",
    "lamborgini": "lamborghini",
    "lamborguini": "lamborghini",
    "lamborghine": "lamborghini",
    "porshe": "porsche",
    "porche": "porsche",
    "porsh": "porsche",
    "meca": "mercedes",
    "mercedez": "mercedes",
    "merceds": "mercedes",
    "benz": "mercedes",
    "ferari": "ferrari",
    "ferrarri": "ferrari",
    "bimmer": "bmw",
    "beemer": "bmw",
    "bm": "bmw",
    "vw": "volkswagen",
    "volks": "volkswagen",
    "volkswagem": "volkswagen",
    "volkswaguen": "volkswagen",
    "chevy": "chevrolet",
    "mitsubish": "mitsubishi",
    "mitsu": "mitsubishi",
    "harley": "harley davidson",
    "hd": "harley davidson",
    "kawa": "kawasaki",
    "kawasak": "kawasaki",
    "nisan": "nissan",
    "nissam": "nissan",
    "toiota": "toyota",
    "toyta": "toyota",
    "subaro": "subaru",
    "mclarem": "mclaren",
    "maclaren": "mclaren",
    "koenigseg": "koenigsegg",
    "konigsegg": "koenigsegg",
    "bugati": "bugatti",
    "buggati": "bugatti",
    "alfa": "alfa romeo",
    "alfaromeu": "alfa romeo",
    "aston": "aston martin",
    "corvete": "corvette",
    "corvet": "corvette",
    "hiundai": "hyundai",
    "hyundae": "hyundai",
    "dodg": "dodge",
    "triump": "triumph",
    "suzuk": "suzuki",
    "iamaha": "yamaha",
    "yamarra": "yamaha",
    "cadilac": "cadillac",
    "bentlei": "bentley",
    "renaut": "renault",
    # Famílias populares da conce (GTA V nativos)
    "haku": "hakuchou",
    "hakucho": "hakuchou",
    "hakuxo": "hakuchou",
    "batti": "bati",
    "italy": "itali",
    "manxes": "manchez",
    "xafter": "schafter",
    "shafter": "schafter",
}

# Palavras de ruído frequentemente digitadas no RP (cores, blindagem, estado)
RP_NOISE_WORDS: frozenset[str] = frozenset(
    {
        # Cores
        "preto",
        "preta",
        "branco",
        "branca",
        "azul",
        "vermelho",
        "vermelha",
        "verde",
        "amarelo",
        "amarela",
        "roxo",
        "roxa",
        "rosa",
        "cinza",
        "prata",
        "dourado",
        "dourada",
        "laranja",
        "marrom",
        "bege",
        "vinho",
        "fosco",
        "fosca",
        "cromado",
        "cromada",
        "camaleao",
        "perolado",
        "grafite",
        # Adjetivos / contexto RP
        "blindado",
        "blindada",
        "tunado",
        "tunada",
        "rebaixado",
        "rebaixada",
        "full",
        "turbo",
        "neon",
        "modificado",
        "modificada",
        "roubado",
        "roubada",
        "clonado",
        "clonada",
        "fuga",
        "carro",
        "moto",
        "veiculo",
        "caminhao",
        "caminhonete",
        "pickup",
        "suv",
        "esportivo",
        "esportiva",
        # Conectores
        "de",
        "da",
        "do",
        "com",
        "em",
        "na",
        "no",
    }
)

# Equivalência de algarismos romanos comuns em modelos (ex.: Evo 10 <-> Evo X, Evo 9 <-> Evo IX)
ROMAN_TO_ARABIC: dict[str, str] = {
    "ii": "2",
    "iii": "3",
    "iv": "4",
    "vi": "6",
    "vii": "7",
    "viii": "8",
    "ix": "9",
    "x": "10",
}

# Apelidos populares de RP (chave compacta [a-z0-9] -> nome oficial no catálogo)
VEHICLE_ALIASES: dict[str, str] = {
    "r34": "Nissan Skyline R34",
    "gtrr34": "Nissan Skyline R34",
    "skyline34": "Nissan Skyline R34",
    "r33": "Nissan Skyline R33",
    "skyline33": "Nissan Skyline R33",
    "r35": "Nissan GT-R35 Nismo",
    "gtr35": "Nissan GT-R35 Nismo",
    "r35nismo": "Nissan GT-R35 Nismo",
    "gtrnismo": "Nissan GT-R35 Nismo",
    "nismo": "Nissan GT-R35 Nismo",
    "r35lbwk": "Nissan GT-R35 LibertyWalk",
    "gtrliberty": "Nissan GT-R35 LibertyWalk",
    "gtrlibertywalk": "Nissan GT-R35 LibertyWalk",
    "lbwk": "Nissan GT-R35 LibertyWalk",
    "gtr50": "Nissan GT-R50",
    "m2": "BMW M2R",
    "m2r": "BMW M2R",
    "c6": "Corvette C6",
    "c7": "Corvette C7",
    "dc5": "Honda Integra Type R DC5",
    "integra": "Honda Integra Type R DC5",
    "integratyper": "Honda Integra Type R DC5",
    "e55": "Mercedes E55 W210 AMG",
    "w210": "Mercedes E55 W210 AMG",
    "e63": "Mercedes Brabus E63S",
    "e63s": "Mercedes Brabus E63S",
    "brabuse63s": "Mercedes Brabus E63S",
    "classex": "Mercedes Class X",
    "classx": "Mercedes Class X",
    "i30": "Hyundai I30N",
    "i30n": "Hyundai I30N",
    "ct5": "Cadillac CT5-V",
    "ct5v": "Cadillac CT5-V",
    "zx25": "Kawasaki Ninja ZX-25R",
    "zx25r": "Kawasaki Ninja ZX-25R",
    "charger": "Dodge Charger RedEye",
    "redeye": "Dodge Charger RedEye",
    "sti": "Subaru Impreza WRX STI",
    "impreza": "Subaru Impreza WRX STI",
    "wrx": "Subaru Impreza WRX STI",
    "wrxsti": "Subaru Impreza WRX STI",
    "sian": "Lamborghini Sian-R",
    "gt3": "Porsche GT3 RS",
    "gt3rs": "Porsche GT3 RS",
    "911gt3": "Porsche GT3 RS",
    "911gt3rs": "Porsche GT3 RS",
    "porsche911": "Porsche GT3 RS",
    "marquinhos": "Porsche GT3 RS",
    "s1000": "BMW S1000R",
    "s1000r": "BMW S1000R",
    "s1000rr": "BMW S1000R",
    "bmws1000": "BMW S1000R",
    "bmws1000rr": "BMW S1000R",
    "r1200": "BMW R1200",
    "f850": "BMW F850",
    "x7": "BMW X7",
    "xm": "BMW XM",
    "q8": "Audi Q8",
    "rs3": "Audi RS3",
    "rs5": "Audi RS5",
    "rs6": "Audi RS6",
    "ttrs": "Audi TT RS",
    "quadrifoglio": "Alfa Romeo Giulia",
    "giuliaquadrifoglio": "Alfa Romeo Giulia",
    "evox": "Mitsubishi Lancer Evo X",
    "evo10": "Mitsubishi Lancer Evo X",
    "lancerx": "Mitsubishi Lancer Evo X",
    "lancer10": "Mitsubishi Lancer Evo X",
    "evo9": "Mitsubishi Lancer Evo IX",
    "evoix": "Mitsubishi Lancer Evo IX",
    "lancer9": "Mitsubishi Lancer Evo IX",
    "fk8": "Honda Civic FK8",
    "civic": "Honda Civic FK8",
    "g80": "BMW M3 G80",
    "e46": "BMW M3 E46",
    "s14": "Nissan Silvia S14",
    "s15": "Nissan Silvia S15",
    "180sx": "Nissan 180SX",
    "a90": "Toyota Supra A90",
    "supraa90": "Toyota Supra A90",
    "mk4": "Supra MK4",
    "supramk4": "Supra MK4",
    "mk7": "Volkswagen Golf MK7",
    "golf": "Volkswagen Golf MK7",
    "rh8": "Elegy RH8",
    "rh5": "Elegy RH-5",
    "dbs": "Aston Martin DBS Superleggera",
    "superleggera": "Aston Martin DBS Superleggera",
    "dbssuperleggera": "Aston Martin DBS Superleggera",
    "vantage": "Aston Martin Vantage",
    "busa": "Suzuki Hayabusa",
    "hayabusa": "Suzuki Hayabusa",
    "cbr": "Honda CBR 1000RR-R",
    "cbr1000": "Honda CBR 1000RR-R",
    "cbr1000rr": "Honda CBR 1000RR-R",
    "r1": "Yamaha YZF R1",
    "yzfr1": "Yamaha YZF R1",
    "vrod": "Harley-Davidson V-Rod",
    "fatboy": "Harley-Davidson Fat Boy",
    "883": "Harley-Davidson Iron 883",
    "iron883": "Harley-Davidson Iron 883",
    "roadglide": "Harley-Davidson Road Glide CVO",
    "roadking": "Harley-Davidson Road King",
    "streetbob": "Harley-Davidson Street Bob",
    "goldwing": "Honda GL 1800 Goldwing",
    "brutale": "MV Agusta Brutale",
    "brutalle": "MV Agusta Brutale",
    "purosangue": "Ferrari Purosangue",
    "trx": "Dodge Ram TRX",
    "ramtrx": "Dodge Ram TRX",
    "ram2500": "Dodge Ram 2500",
    "wildtrak": "Ford Ranger Wildtrak",
    "ranger": "Ford Ranger Wildtrak",
    "sl63": "Mercedes-AMG SL 63",
    "amgsl63": "Mercedes-AMG SL 63",
    "a45": "Mercedes A45 AMG",
    "a45amg": "Mercedes A45 AMG",
    "gt63": "Mercedes GT63S",
    "gt63s": "Mercedes GT63S",
    "812": "Ferrari 812 Superfast",
    "superfast": "Ferrari 812 Superfast",
    "458": "Ferrari 458 Italia",
    "458italia": "Ferrari 458 Italia",
    "918": "Porsche 918 Spider",
    "918spyder": "Porsche 918 Spider",
    "918spider": "Porsche 918 Spider",
    "cayenne": "Porsche Cayenne Turbo S",
    "panamera": "Porsche Panamera",
    "chiron": "Bugatti Chiron 2019",
    "lfa": "Lexus LFA 2011",
    "lc500": "Lexus LC500",
    "agera": "Koenigsegg Agera RS",
    "senna": "McLaren Senna GTR",
    "p1": "McLaren P1",
    "urus": "Lamborghini Urus",
    "huracan": "Lamborghini Huracan",
    "aventador": "Lamborghini Aventador",
    "gallardo": "Lamborghini Gallardo",
    "temerario": "Lamborghini Temerário",
    "kurumablindado": "Kuruma",
    "coruma": "Kuruma",
    "corumablindado": "Kuruma",
    "cb500": "Honda CB500X",
    "cb500x": "Honda CB500X",
    "tiger": "Triumph Tiger 1200",
    "tiger1200": "Triumph Tiger 1200",
    "africatwin": "Honda Africa Twin",
    "gt86": "Toyota GT86",
    "s2000": "Honda S2000",
    "grcorolla": "Toyota GR Corolla",
    "corolla": "Toyota Corolla",
    "amarok": "Volkswagen Amarok",
    "duster": "Renault Duster",
    "tundra": "Toyota Tundra",
    "s10": "Chevrolet S10",
    "rx7": "Mazda RX-7",
    "rx8": "Mazda RX-8",
    # Apelidos populares da conce (GTA V nativos de fuga)
    "hakudrag": "Hakuchou Drag",
    "hakuchoudrag": "Hakuchou Drag",
    "sanche": "Sanchez",
    "sanxes": "Sanchez",
    "sanches": "Sanchez",
    "batirr": "Bati 801RR",
    "bati801rr": "Bati 801RR",
    "bati801": "Bati 801",
    "xinobi": "Shinobi",
    "xotaro": "Shotaro",
    "pcj": "PCJ 600",
    "pcj600": "PCJ 600",
    "doublet": "Double-T",
    "zento": "Zentorno",
    "zentono": "Zentorno",
    "krieguer": "Krieger",
    "kriger": "Krieger",
    "emeru": "Emerus",
    "paria": "Pariah",
    "italigto": "Itali GTO",
    "gto": "Itali GTO",
    "italirsx": "Itali RSX",
    "rsx": "Itali RSX",
    "italigtb": "Itali GTB",
    "gtb": "Itali GTB",
    "wagner": "Vagner",
    "xa21": "XA-21",
    "comoda": "Komoda",
    "calicogtf": "Calico GTF",
    "gtf": "Calico GTF",
    "vectra": "Vectre",
    "deveste": "Deveste Eight",
    "deveste8": "Deveste Eight",
    "devesteeight": "Deveste Eight",
    "oziris": "Osiris",
    "turismor": "Turismo R",
    "omaggio": "Turismo Omaggio",
    "schafterv12": "Schafter V12",
    "v12": "Schafter V12",
    "banshee900r": "Banshee 900R",
    "900r": "Banshee 900R",
    "jesterrr": "Jester RR",
    "sultanrs": "Sultan RS",
    "sultanclassic": "Sultan Classic",
    "comets2": "Comet S2",
    "cometsr": "Comet SR",
    "re7b": "RE-7B",
    "toreroxo": "Torero XO",
    "entitymt": "Entity MT",
    "entityxf": "Entity XF",
    "entityxxr": "Entity XXR",
    "tailgaters": "Tailgater S",
    "blistakanjo": "Blista Kanjo",
}


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    cleaned = re.sub(r"[-_/.,()+]+", " ", stripped.lower())
    return " ".join(cleaned.split())


def _compact(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "", stripped.lower())


def _strip_brand(norm_text: str) -> str:
    for brand in BRAND_PREFIXES:
        prefix = f"{brand} "
        if norm_text.startswith(prefix) and len(norm_text) > len(prefix):
            return norm_text[len(prefix) :].strip()
    return norm_text


def _apply_brand_synonyms_and_roman(norm_text: str) -> str:
    tokens = norm_text.split()
    out: list[str] = []
    for tok in tokens:
        mapped = BRAND_SYNONYMS.get(tok, tok)
        if mapped in ROMAN_TO_ARABIC and len(tokens) >= 2:
            mapped = ROMAN_TO_ARABIC[mapped]
        out.append(mapped)
    return " ".join(out)


def _strip_rp_noise(norm_text: str) -> str:
    tokens = norm_text.split()
    if len(tokens) < 2:
        return norm_text
    kept = [t for t in tokens if t not in RP_NOISE_WORDS]
    return " ".join(kept) if kept else norm_text


def _phonetic_pt(text: str) -> str:
    """Impressão fonética leve em PT-BR para capturar erros acústicos comuns."""
    s = _compact(text)
    if not s:
        return ""
    s = s.replace("ph", "f").replace("sh", "x").replace("ch", "x")
    s = s.replace("ck", "k").replace("qu", "k").replace("y", "i").replace("w", "v")
    s = re.sub(r"c(?=[ei])", "s", s)
    s = s.replace("c", "k").replace("z", "s")
    if len(s) > 1:
        s = s[0] + s[1:].replace("h", "")
    # Colapsa letras duplicadas (ferrari -> ferari, corolla -> korola, bugatti -> bugati)
    s = re.sub(r"(.)\1+", r"\1", s)
    return s


def _ngrams(s: str) -> frozenset[str]:
    if not s:
        return frozenset()
    if len(s) <= 2:
        return frozenset({s})
    grams = {s[i : i + 2] for i in range(len(s) - 1)}
    if len(s) >= 3:
        grams.update(s[i : i + 3] for i in range(len(s) - 2))
    return frozenset(grams)


def _dice_similarity(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return (2.0 * inter) / (len(a) + len(b))


# Mapa de coordenadas QWERTY (letras apenas — dígitos nunca têm desconto de vizinhança)
_QWERTY_ROWS = (
    ("q", "w", "e", "r", "t", "y", "u", "i", "o", "p"),
    ("a", "s", "d", "f", "g", "h", "j", "k", "l"),
    ("z", "x", "c", "v", "b", "n", "m"),
)
_QWERTY_ROW_OFFSET = (0.0, 0.25, 0.75)
_QWERTY_POS: dict[str, tuple[float, float]] = {
    ch: (float(r_idx), float(c_idx) + _QWERTY_ROW_OFFSET[r_idx])
    for r_idx, row in enumerate(_QWERTY_ROWS)
    for c_idx, ch in enumerate(row)
}
_QWERTY_SUB_COST: dict[tuple[str, str], float] = {}
for _c1, (_r1, _x1) in _QWERTY_POS.items():
    for _c2, (_r2, _x2) in _QWERTY_POS.items():
        if _c1 == _c2:
            continue
        _dist = ((_r1 - _r2) ** 2 + (_x1 - _x2) ** 2) ** 0.5
        if _dist <= 1.45:
            _QWERTY_SUB_COST[(_c1, _c2)] = 0.55


def _damerau_levenshtein_sim(a: str, b: str) -> float:
    """
    Similaridade normalizada (0..1) via Damerau-Levenshtein ponderado por teclado QWERTY:
    - Teclas vizinhas no QWERTY (ex.: m/n em "kuruna"/"sultam", e/r em "elrgy") custam 0.55.
    - Transposição de letras adjacentes (ex.: "kruma", "zentrono") custa 0.85.
    - Dígitos mantêm custo cheio (1.0) para proteger códigos de modelo (M5 vs M3, R32 vs R34).
    """
    if a == b:
        return 1.0
    la, lb = len(a), len(b)
    if la == 0 or lb == 0:
        return 0.0
    max_len = max(la, lb)
    if abs(la - lb) > max_len * 0.55:
        return 0.0

    prev2: list[float] = []
    prev1: list[float] = [float(j) for j in range(lb + 1)]
    for i in range(1, la + 1):
        curr: list[float] = [float(i)] + [0.0] * lb
        ai = a[i - 1]
        for j in range(1, lb + 1):
            bj = b[j - 1]
            cost = 0.0 if ai == bj else _QWERTY_SUB_COST.get((ai, bj), 1.0)
            best = min(
                prev1[j] + 1.0,       # deleção
                curr[j - 1] + 1.0,    # inserção
                prev1[j - 1] + cost,  # substituição (ponderada por QWERTY)
            )
            if i > 1 and j > 1 and ai == b[j - 2] and a[i - 2] == bj:
                transp = prev2[j - 2] + 0.85
                if transp < best:
                    best = transp
            curr[j] = best
        prev2 = prev1
        prev1 = curr

    return max(0.0, 1.0 - (prev1[lb] / max_len))


def _extract_digit_groups(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"\d+", text))


@dataclass(frozen=True)
class _IndexedVehicle:
    item: VeiculoCatalogo
    norm: str
    norm_roman: str
    compact: str
    compact_roman: str
    core_norm: str
    core_compact: str
    phonetic_full: str
    phonetic_core: str
    words: frozenset[str]
    words_roman: frozenset[str]
    ngrams_full: frozenset[str]
    ngrams_core: frozenset[str]
    digits: tuple[str, ...]
    spawn_compact: str


@dataclass
class _GuildVehicleIndex:
    items: list[VeiculoCatalogo]
    indexed: list[_IndexedVehicle]
    by_norm: dict[str, VeiculoCatalogo]
    by_comp: dict[str, VeiculoCatalogo]
    by_comp_roman: dict[str, VeiculoCatalogo]
    by_spawn: dict[str, VeiculoCatalogo]
    by_core_comp: dict[str, list[VeiculoCatalogo]]
    known_brands: frozenset[str]
    learned_aliases: dict[str, tuple[str, int]]


def _build_index(
    items: list[VeiculoCatalogo],
    learned_aliases: Optional[dict[str, tuple[str, int]]] = None,
) -> _GuildVehicleIndex:
    indexed: list[_IndexedVehicle] = []
    by_norm: dict[str, VeiculoCatalogo] = {}
    by_comp: dict[str, VeiculoCatalogo] = {}
    by_comp_roman: dict[str, VeiculoCatalogo] = {}
    by_spawn: dict[str, VeiculoCatalogo] = {}
    by_core_comp: dict[str, list[VeiculoCatalogo]] = {}
    brands_present: set[str] = set()

    for item in items:
        n = _norm(item.nome)
        n_rom = _apply_brand_synonyms_and_roman(n)
        c = _compact(item.nome)
        c_rom = _compact(n_rom)
        core_n = _strip_brand(n)
        core_c = _compact(core_n)
        spawn_c = _compact(item.spawn or "")

        by_norm.setdefault(n, item)
        by_comp.setdefault(c, item)
        by_comp_roman.setdefault(c_rom, item)
        if spawn_c:
            by_spawn.setdefault(spawn_c, item)
        if core_c:
            by_core_comp.setdefault(core_c, []).append(item)
            core_rom_c = _compact(_apply_brand_synonyms_and_roman(core_n))
            if core_rom_c and core_rom_c != core_c:
                by_core_comp.setdefault(core_rom_c, []).append(item)

        for brand in BRAND_PREFIXES:
            if n == brand or n.startswith(f"{brand} "):
                brands_present.add(brand)
                break

        indexed.append(
            _IndexedVehicle(
                item=item,
                norm=n,
                norm_roman=n_rom,
                compact=c,
                compact_roman=c_rom,
                core_norm=core_n,
                core_compact=core_c,
                phonetic_full=_phonetic_pt(n_rom),
                phonetic_core=_phonetic_pt(core_n),
                words=frozenset(n.split()),
                words_roman=frozenset(n_rom.split()),
                ngrams_full=_ngrams(c_rom),
                ngrams_core=_ngrams(core_c),
                digits=_extract_digit_groups(n_rom),
                spawn_compact=spawn_c,
            )
        )

    return _GuildVehicleIndex(
        items=items,
        indexed=indexed,
        by_norm=by_norm,
        by_comp=by_comp,
        by_comp_roman=by_comp_roman,
        by_spawn=by_spawn,
        by_core_comp=by_core_comp,
        known_brands=frozenset(brands_present),
        learned_aliases=dict(learned_aliases or {}),
    )


class VeiculoRepository:
    """Repositório do catálogo de veículos (loja da cidade + civis nativos GTA V)."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self._index_cache: dict[int, _GuildVehicleIndex] = {}

    def _invalidate_cache(self, guild_id: int) -> None:
        self._index_cache.pop(guild_id, None)

    async def _load_learned_aliases(self, guild_id: int) -> dict[str, tuple[str, int]]:
        async with self.db.session() as session:
            rows = list(
                (
                    await session.scalars(
                        select(VeiculoApelido).where(VeiculoApelido.guild_id == guild_id)
                    )
                ).all()
            )
        return {row.apelido_compacto: (row.veiculo_nome, int(row.usos)) for row in rows}

    async def _get_index(self, guild_id: int) -> _GuildVehicleIndex:
        cached = self._index_cache.get(guild_id)
        if cached is not None:
            return cached
        items = await self.list_veiculos(guild_id, apenas_ativos=True)
        learned = await self._load_learned_aliases(guild_id)
        index = _build_index(items, learned_aliases=learned)
        self._index_cache[guild_id] = index
        return index

    async def record_learned_alias(
        self,
        guild_id: int,
        raw_input: str,
        chosen_model: str,
    ) -> bool:
        """
        Registra apelido confirmado pela equipe no dropdown de desambiguação.
        - Nunca sequestra marcas ou famílias multi-modelo ("BMW", "porshe", "Sultan", "Elegy", "M3").
        - Após 2 confirmações consistentes para o mesmo modelo, passa a resolver direto.
        - Com 1 confirmação, já promove o modelo para o topo das sugestões e do autocomplete.
        """
        cleaned = " ".join((raw_input or "").split()).strip()
        target_clean = " ".join((chosen_model or "").split()).strip()
        if not cleaned or not target_clean:
            return False

        index = await self._get_index(guild_id)
        target_item = index.by_norm.get(_norm(target_clean))
        if target_item is None:
            return False

        q_norm = _norm(cleaned)
        q_clean = _strip_rp_noise(q_norm)
        effective_norm = q_clean if len(_compact(q_clean)) >= 2 else q_norm
        key = _compact(effective_norm)
        if len(key) < 2 or len(key) > 80:
            return False

        # Não grava se já for igual ao próprio modelo, marca conhecida ou família multi-modelo
        if key == _compact(target_item.nome):
            return False
        if effective_norm in BRAND_PREFIXES or effective_norm in BRAND_SYNONYMS:
            return False
        if self._find_family_matches(index, effective_norm):
            return False

        async with self.db.session() as session:
            existing = await session.scalar(
                select(VeiculoApelido).where(
                    VeiculoApelido.guild_id == guild_id,
                    VeiculoApelido.apelido_compacto == key,
                )
            )
            if existing is None:
                session.add(
                    VeiculoApelido(
                        guild_id=guild_id,
                        apelido_compacto=key,
                        apelido_original=cleaned[:120],
                        veiculo_nome=target_item.nome,
                        usos=1,
                    )
                )
            elif _norm(existing.veiculo_nome) == _norm(target_item.nome):
                existing.usos = int(existing.usos) + 1
                existing.apelido_original = cleaned[:120]
            else:
                existing.veiculo_nome = target_item.nome
                existing.apelido_original = cleaned[:120]
                existing.usos = 1
            await session.flush()

        self._invalidate_cache(guild_id)
        return True

    async def ensure_seeded(self, guild_id: int) -> int:
        """Garante que o servidor tenha a base inicial de veículos carregada (idempotente)."""
        await self.db.ensure_guild_seeded(guild_id)
        async with self.db.session() as session:
            existing_count = await session.scalar(
                select(func.count(VeiculoCatalogo.id)).where(
                    VeiculoCatalogo.guild_id == guild_id
                )
            )
            if existing_count and int(existing_count) > 0:
                return int(existing_count)

            defaults = load_default_veiculos()
            for item in defaults:
                session.add(
                    VeiculoCatalogo(
                        guild_id=guild_id,
                        nome=str(item["nome"]),
                        spawn=item["spawn"],
                        categoria=str(item["categoria"]),
                        origem=str(item["origem"]),
                        ativo=True,
                    )
                )
            await session.flush()
            self._invalidate_cache(guild_id)
            return len(defaults)

    async def count_veiculos(self, guild_id: int) -> dict[str, int]:
        await self.ensure_seeded(guild_id)
        async with self.db.session() as session:
            rows = (
                await session.execute(
                    select(VeiculoCatalogo.origem, func.count(VeiculoCatalogo.id))
                    .where(
                        VeiculoCatalogo.guild_id == guild_id,
                        VeiculoCatalogo.ativo.is_(True),
                    )
                    .group_by(VeiculoCatalogo.origem)
                )
            ).all()
        counts = {str(origem): int(qty) for origem, qty in rows}
        cidade = counts.get("cidade", 0)
        gta = counts.get("gta_nativo", 0)
        outros = sum(v for k, v in counts.items() if k not in {"cidade", "gta_nativo"})
        return {
            "total": cidade + gta + outros,
            "cidade": cidade,
            "gta_nativo": gta,
        }

    async def list_veiculos(
        self,
        guild_id: int,
        *,
        apenas_ativos: bool = True,
        origem: Optional[str] = None,
    ) -> list[VeiculoCatalogo]:
        await self.ensure_seeded(guild_id)
        async with self.db.session() as session:
            stmt = select(VeiculoCatalogo).where(VeiculoCatalogo.guild_id == guild_id)
            if apenas_ativos:
                stmt = stmt.where(VeiculoCatalogo.ativo.is_(True))
            if origem:
                stmt = stmt.where(VeiculoCatalogo.origem == origem)
            items = list((await session.scalars(stmt)).all())
        items.sort(key=lambda v: (0 if v.origem == "cidade" else 1, _norm(v.nome)))
        return items

    async def search_veiculos(
        self,
        guild_id: int,
        query: str = "",
        *,
        limit: int = 25,
        apenas_ativos: bool = True,
    ) -> list[VeiculoCatalogo]:
        """
        Busca rápida, tolerante a acentos, sinônimos de marca e apelidos RP para autocomplete.
        Prioriza: match exato/apelido > começa com > palavra começa com > contém > similaridade.
        """
        if apenas_ativos:
            index = await self._get_index(guild_id)
            items = index.items
        else:
            items = await self.list_veiculos(guild_id, apenas_ativos=False)
            index = _build_index(items)

        q_raw = _norm(query)
        q_comp = _compact(query)
        if not q_raw:
            return items[:limit]

        q_expanded = _apply_brand_synonyms_and_roman(q_raw)
        q_exp_comp = _compact(q_expanded)
        tokens = q_expanded.split()

        # Apelido direto (curado ou aprendido pela equipe) aparece sempre em 1º lugar
        learned_hit = index.learned_aliases.get(q_comp) or index.learned_aliases.get(q_exp_comp)
        alias_target = (
            (learned_hit[0] if learned_hit else None)
            or VEHICLE_ALIASES.get(q_comp)
            or VEHICLE_ALIASES.get(q_exp_comp)
        )
        alias_norm = _norm(alias_target) if alias_target else ""

        scored: list[tuple[int, int, str, VeiculoCatalogo]] = []
        for entry in index.indexed:
            item = entry.item
            nome_n = entry.norm
            nome_rom = entry.norm_roman
            nome_c = entry.compact
            spawn_n = _norm(item.spawn or "")
            cat_n = _norm(item.categoria)
            haystack = f"{nome_n} {nome_rom} {spawn_n} {cat_n}"

            is_alias = bool(alias_norm and nome_n == alias_norm)
            matches_tokens = all(tok in haystack for tok in tokens)
            matches_compact = bool(q_comp) and (
                q_comp in nome_c
                or q_exp_comp in entry.compact_roman
                or (entry.spawn_compact and q_comp in entry.spawn_compact)
            )
            if not (is_alias or matches_tokens or matches_compact):
                continue

            if is_alias or nome_n == q_raw or nome_c == q_comp or (spawn_n and spawn_n == q_raw):
                rank = 0
            elif (
                nome_n.startswith(q_raw)
                or nome_rom.startswith(q_expanded)
                or nome_c.startswith(q_comp)
                or (spawn_n and spawn_n.startswith(q_raw))
            ):
                rank = 1
            elif any(w.startswith(q_raw) or w.startswith(q_expanded) for w in entry.words_roman):
                rank = 2
            else:
                rank = 3

            origem_prio = 0 if item.origem == "cidade" else 1
            scored.append((rank, origem_prio, nome_n, item))

        if scored:
            scored.sort(key=lambda t: (t[0], t[1], t[2]))
            return [entry[3] for entry in scored[:limit]]

        # Fallback fuzzy para autocomplete quando o piloto digitou com erro leve ("porshe", "kurma")
        if len(q_comp) >= 3:
            fuzzy_ranked = self._score_candidates(index, q_expanded)
            return [entry.item for score, entry in fuzzy_ranked[:limit] if score >= 0.62]

        return []

    def _try_direct_match(
        self, index: _GuildVehicleIndex, candidate_norm: str
    ) -> Optional[VeiculoCatalogo]:
        """Resolve match inequívoco (exato, compacto, spawn, apelido RP ou núcleo único sem marca)."""
        if not candidate_norm:
            return None

        c_norm = candidate_norm
        c_rom = _apply_brand_synonyms_and_roman(c_norm)
        c_comp = _compact(c_norm)
        c_rom_comp = _compact(c_rom)
        if not c_comp:
            return None

        # 1. Exato normalizado ou compacto (incluindo conversão de romanos "Evo 10" -> "Evo X")
        for key in (c_norm, c_rom):
            if key in index.by_norm:
                return index.by_norm[key]
        for key in (c_comp, c_rom_comp):
            if key in index.by_comp:
                return index.by_comp[key]
            if key in index.by_comp_roman:
                return index.by_comp_roman[key]

        # 2. Exato por spawn GTA V ("elegy2", "sultanrs")
        if c_comp in index.by_spawn:
            return index.by_spawn[c_comp]

        # 3. Apelidos aprendidos pela equipe (confirmados 2+ vezes) e apelidos curados de RP
        for key in (c_comp, c_rom_comp):
            learned = index.learned_aliases.get(key)
            if learned and learned[1] >= 2:
                target_item = index.by_norm.get(_norm(learned[0]))
                if target_item is not None:
                    return target_item
            alias_target = VEHICLE_ALIASES.get(key)
            if alias_target:
                target_item = index.by_norm.get(_norm(alias_target))
                if target_item is not None:
                    return target_item

        # 4. Match exato pelo núcleo do modelo sem marca ("rx7" -> "Mazda RX-7", "panamera" -> "Porsche Panamera")
        c_core_comp = _compact(_strip_brand(c_rom))
        for candidate_key in (c_comp, c_rom_comp, c_core_comp):
            if not candidate_key:
                continue
            core_matches = index.by_core_comp.get(candidate_key)
            if not core_matches:
                continue
            # Deduplica por id preservando ordem
            unique_matches: list[VeiculoCatalogo] = []
            seen_ids: set[int] = set()
            for m in core_matches:
                if m.id not in seen_ids:
                    seen_ids.add(m.id)
                    unique_matches.append(m)
            if len(unique_matches) == 1:
                return unique_matches[0]
            city_only = [m for m in unique_matches if m.origem == "cidade"]
            if len(city_only) == 1:
                return city_only[0]

        return None

    def _find_family_matches(
        self, index: _GuildVehicleIndex, norm_query: str
    ) -> list[VeiculoCatalogo]:
        """
        Detecta se a entrada representa uma marca ou família com múltiplos modelos
        (ex.: "BMW", "porshe", "lambo", "M3", "Skyline", "Supra", "Sultan", "Elegy", "Evo", "GTR").
        """
        expanded = _apply_brand_synonyms_and_roman(norm_query)
        tokens = expanded.split()
        if not tokens or len(_compact(expanded)) < 2:
            return []

        # Se for um apelido específico inequívoco (ex.: "r34", "rx7", "s1000rr"), não abre família
        if _compact(norm_query) in VEHICLE_ALIASES or _compact(expanded) in VEHICLE_ALIASES:
            return []

        # 1. Match por palavras inteiras (ex.: "bmw", "sultan", "elegy", "m3", "evo", "supra")
        word_matches: list[VeiculoCatalogo] = []
        for entry in index.indexed:
            if all(tok in entry.words or tok in entry.words_roman for tok in tokens):
                word_matches.append(entry.item)

        if 2 <= len(word_matches) <= 25:
            word_matches.sort(
                key=lambda v: (
                    0 if _norm(v.nome) in {norm_query, expanded} else 1,
                    0 if v.origem == "cidade" else 1,
                    _norm(v.nome),
                )
            )
            return word_matches

        # 2. Match por família compacta quando token único tem 3+ chars (ex.: "gtr" -> GT-R35/GT-R50/Senna GTR)
        if len(tokens) == 1 and len(tokens[0]) >= 3:
            tok = tokens[0]
            # 2a. Fuzzy contra marcas conhecidas (ex.: "porche" -> "porsche", "lamborguini" -> "lamborghini")
            best_brand: Optional[str] = None
            best_brand_sim = 0.0
            for brand in index.known_brands:
                brand_first = brand.split()[0]
                sim = max(
                    _damerau_levenshtein_sim(tok, _compact(brand)),
                    _damerau_levenshtein_sim(tok, brand_first),
                )
                if sim > best_brand_sim:
                    best_brand_sim = sim
                    best_brand = brand

            if best_brand is not None and best_brand_sim >= 0.80:
                brand_words = set(best_brand.split())
                brand_matches = [
                    e.item for e in index.indexed if brand_words.issubset(e.words)
                ]
                if 2 <= len(brand_matches) <= 25:
                    brand_matches.sort(
                        key=lambda v: (0 if v.origem == "cidade" else 1, _norm(v.nome))
                    )
                    return brand_matches

            # 2b. Prefixo/compacto de família (ex.: "gtr" -> GT-R35 Nismo, GT-R35 LibertyWalk, GT-R50)
            if tok == "gtr":
                gtr_matches = [
                    e.item for e in index.indexed if "gtr" in e.compact
                ]
                if 2 <= len(gtr_matches) <= 25:
                    gtr_matches.sort(
                        key=lambda v: (0 if v.origem == "cidade" else 1, _norm(v.nome))
                    )
                    return gtr_matches

        return []

    def _score_candidates(
        self, index: _GuildVehicleIndex, norm_query: str
    ) -> list[tuple[float, _IndexedVehicle]]:
        """
        Motor local multi-sinal em 2 estágios (< 15ms sobre 599 veículos):
        - Estágio 1 (pré-filtro ultrarrápido): N-gramas Dice + sobreposição de palavras + comprimento.
        - Estágio 2 (ranqueamento fino no Top 60): Damerau-Levenshtein + Fonética PT-BR +
          Token-Set + SequenceMatcher + guarda rigorosa de código numérico.
        """
        q_rom = _apply_brand_synonyms_and_roman(norm_query)
        q_comp = _compact(q_rom)
        if len(q_comp) < 3:
            return []

        q_core_norm = _strip_brand(q_rom)
        q_core_comp = _compact(q_core_norm)
        q_phon = _phonetic_pt(q_rom)
        q_core_phon = _phonetic_pt(q_core_norm)
        q_ngrams = _ngrams(q_comp)
        q_core_ngrams = _ngrams(q_core_comp)
        q_phon_ngrams = _ngrams(q_phon)
        q_tokens = q_rom.split()
        q_digits = _extract_digit_groups(q_rom)

        # Estágio 1: pré-filtro barato em C-speed (interseção de sets de n-gramas) -> reduz 599 para Top 60
        shortlist_raw: list[tuple[float, float, _IndexedVehicle]] = []
        for entry in index.indexed:
            # Guarda de código numérico: impede confundir "BMW M5" com "BMW M3" ou "R32" com "R34"
            digit_penalty = 0.0
            if q_digits:
                entry_digits_set = set(entry.digits)
                if not entry_digits_set:
                    digit_penalty = 0.32
                else:
                    matched_digits = sum(1 for d in q_digits if d in entry_digits_set)
                    if matched_digits == 0:
                        digit_penalty = 0.38
                    elif matched_digits < len(q_digits):
                        digit_penalty = 0.14

            dice_full = _dice_similarity(q_ngrams, entry.ngrams_full)
            dice_core = (
                max(
                    _dice_similarity(q_core_ngrams, entry.ngrams_core),
                    _dice_similarity(q_ngrams, entry.ngrams_core),
                )
                if entry.ngrams_core
                else 0.0
            )
            dice_best = max(dice_full, dice_core)

            # Impulso rápido no pré-filtro para fonética idêntica ou prefixo/palavra compartilhada
            cheap_boost = 0.0
            if q_phon and (q_phon == entry.phonetic_full or q_phon == entry.phonetic_core):
                cheap_boost = 0.60
            elif q_core_phon and q_core_phon == entry.phonetic_core:
                cheap_boost = 0.55
            elif len(q_tokens) >= 2 and any(t in entry.words_roman for t in q_tokens):
                cheap_boost = 0.35
            elif len(q_comp) >= 4 and (
                entry.compact_roman.startswith(q_comp[:3])
                or entry.core_compact.startswith(q_comp[:3])
                or _dice_similarity(q_phon_ngrams, _ngrams(entry.phonetic_core)) >= 0.45
            ):
                cheap_boost = 0.20

            quick_score = max(dice_best, cheap_boost) - digit_penalty * 0.5
            if quick_score >= 0.18:
                shortlist_raw.append((quick_score, digit_penalty, entry))

        shortlist_raw.sort(key=lambda t: -t[0])
        candidates = shortlist_raw[:60]

        # Estágio 2: pontuação profunda apenas nos candidatos promissores
        scored: list[tuple[float, _IndexedVehicle]] = []
        for _, digit_penalty, entry in candidates:
            # Sinal 1: Damerau-Levenshtein (full e núcleo sem marca)
            dl_full = _damerau_levenshtein_sim(q_comp, entry.compact_roman)
            dl_core = (
                _damerau_levenshtein_sim(q_core_comp, entry.core_compact)
                if len(q_core_comp) >= 3 and len(entry.core_compact) >= 3
                else 0.0
            )
            dl_q_vs_core = (
                _damerau_levenshtein_sim(q_comp, entry.core_compact)
                if len(entry.core_compact) >= 3
                else 0.0
            )
            dl_best = max(dl_full, dl_core, dl_q_vs_core)

            # Sinal 2: SequenceMatcher para substrings contíguas / deleções
            seq_best = max(
                difflib.SequenceMatcher(None, q_comp, entry.compact_roman).ratio(),
                difflib.SequenceMatcher(None, q_core_comp, entry.core_compact).ratio()
                if len(q_core_comp) >= 4 and len(entry.core_compact) >= 4
                else 0.0,
            )
            edit_best = max(dl_best, seq_best)

            # Sinal 3: N-gramas (Dice)
            dice_full = _dice_similarity(q_ngrams, entry.ngrams_full)
            dice_core = (
                max(
                    _dice_similarity(q_core_ngrams, entry.ngrams_core),
                    _dice_similarity(q_ngrams, entry.ngrams_core),
                )
                if entry.ngrams_core
                else 0.0
            )
            dice_best = max(dice_full, dice_core)

            # Sinal 4: Fonética PT-BR ("corola" <-> "corolla", "ferari" <-> "ferrari", "coruma" <-> "kuruma")
            phon_full = _damerau_levenshtein_sim(q_phon, entry.phonetic_full)
            phon_core = (
                max(
                    _damerau_levenshtein_sim(q_core_phon, entry.phonetic_core),
                    _damerau_levenshtein_sim(q_phon, entry.phonetic_core),
                )
                if len(q_core_phon) >= 3 and len(entry.phonetic_core) >= 3
                else 0.0
            )
            phon_best = max(phon_full, phon_core)

            # Sinal 5: Token-Set Fuzzy ("G80 M3", "Panamera Porshe", "2500 Ram", "sultn", "elegi")
            token_score = 0.0
            if len(q_tokens) >= 2 and entry.words_roman:
                tok_sims: list[float] = []
                for qt in q_tokens:
                    best_t = 0.0
                    for ew in entry.words_roman:
                        if qt == ew:
                            best_t = 1.0
                            break
                        sim_t = _damerau_levenshtein_sim(qt, ew)
                        if sim_t > best_t:
                            best_t = sim_t
                    tok_sims.append(best_t)
                mean_q = sum(tok_sims) / len(tok_sims)
                coverage_bonus = len(q_tokens) / max(len(q_tokens), len(entry.words_roman))
                token_score = mean_q * (0.88 + 0.12 * coverage_bonus)
            elif len(q_tokens) == 1 and len(q_tokens[0]) >= 4:
                qt = q_tokens[0]
                best_w = max(
                    (_damerau_levenshtein_sim(qt, ew) for ew in entry.words_roman if len(ew) >= 4),
                    default=0.0,
                )
                token_score = best_w * 0.92

            # Combinação calibrada: edição forte + fonética PT-BR + reforço de n-gramas / tokens
            compact_score = 0.56 * edit_best + 0.28 * phon_best + 0.16 * dice_best
            if phon_best >= 0.99 and edit_best >= 0.72:
                compact_score = max(compact_score, 0.91)

            token_combined = (
                0.80 * token_score + 0.20 * phon_best
                if len(q_tokens) >= 2
                else token_score
            )
            base_score = max(compact_score, token_combined)

            # Prefixo exato em token longo ganha pequeno impulso
            if len(q_comp) >= 4 and (
                entry.compact_roman.startswith(q_comp) or entry.core_compact.startswith(q_comp)
            ):
                base_score = min(1.0, base_score + 0.04)

            # Leve preferência para veículos da cidade em empate técnico
            if entry.item.origem == "cidade":
                base_score += 0.008

            final_score = max(0.0, base_score - digit_penalty)
            if final_score >= 0.62:
                scored.append((final_score, entry))

        scored.sort(
            key=lambda pair: (
                -pair[0],
                0 if pair[1].item.origem == "cidade" else 1,
                pair[1].norm,
            )
        )
        return scored

    async def resolve_vehicle_input(
        self, guild_id: int, raw_input: str
    ) -> VehicleResolution:
        """
        Motor local completo de inferência e desambiguação de veículos (< 20ms):
        1. Match direto (exato, compacto, spawn, apelido RP, núcleo sem marca).
        2. Limpeza inteligente de ruído RP (cores/blindado/tunado: "Kuruma preto", "R34 roxo").
        3. Desambiguação de marca ou família (incluindo sinônimos/typos: "BMW", "porshe", "lambo",
           "mercedez", "volks", "Sultan", "Elegy", "Skyline", "Supra", "M3", "GTR", "Evo").
        4. Scorer multi-sinal (Damerau-Levenshtein + N-gramas + Fonética PT-BR + Token-Set +
           guarda numérica):
           - Alta confiança clara -> padroniza direto.
           - Confiança média ou empate entre variantes -> abre dropdown de confirmação (1 clique).
           - Desconhecido / fora do catálogo -> preserva o texto original sem chutar errado.
        """
        cleaned = " ".join((raw_input or "").split()).strip()
        if not cleaned:
            return VehicleResolution(resolved_name=cleaned)

        q_norm = _norm(cleaned)
        q_comp = _compact(cleaned)
        if not q_comp:
            return VehicleResolution(resolved_name=cleaned[:120])

        index = await self._get_index(guild_id)
        tokens = q_norm.split()

        # 1. Modelo composto exato (2+ palavras), ex.: "Sultan RS", "Elegy RH8", "Bati 801"
        if len(tokens) >= 2:
            if q_norm in index.by_norm:
                return VehicleResolution(resolved_name=index.by_norm[q_norm].nome)
            if q_comp in index.by_comp:
                return VehicleResolution(resolved_name=index.by_comp[q_comp].nome)

        # 2. Família / marca com múltiplos modelos (ex.: "BMW", "porshe", "lambo", "Sultan", "Elegy")
        q_clean_noise = _strip_rp_noise(q_norm)
        family_candidates = self._find_family_matches(index, q_norm)
        if not family_candidates and q_clean_noise != q_norm:
            family_candidates = self._find_family_matches(index, q_clean_noise)

        if family_candidates:
            # Se o piloto digitou 2+ tokens que já apontam diretamente para um modelo único via apelido/exato
            # (ex.: "Kuruma blindado", "R34 roxo"), tenta match direto primeiro antes de abrir família
            direct_after_noise = (
                self._try_direct_match(index, q_clean_noise)
                if q_clean_noise != q_norm
                else None
            )
            if direct_after_noise is not None and len(q_clean_noise.split()) >= 1 and _compact(q_clean_noise) in VEHICLE_ALIASES:
                return VehicleResolution(resolved_name=direct_after_noise.nome)

            return VehicleResolution(
                resolved_name=cleaned[:120],
                needs_choice=True,
                candidates=tuple(family_candidates),
            )

        # 3. Match direto na entrada original ou após remover ruído de cor/estado ("Kuruma preto", "R34 roxo")
        direct = self._try_direct_match(index, q_norm)
        if direct is not None:
            return VehicleResolution(resolved_name=direct.nome)

        if q_clean_noise != q_norm:
            direct_clean = self._try_direct_match(index, q_clean_noise)
            if direct_clean is not None:
                return VehicleResolution(resolved_name=direct_clean.nome)

        # 3b. Apelido aprendido com 1 confirmação prévia -> promove no topo para confirmar a 2ª vez
        learned_hint: Optional[VeiculoCatalogo] = None
        for key in (q_comp, _compact(q_clean_noise)):
            learned_entry = index.learned_aliases.get(key)
            if learned_entry and learned_entry[1] == 1:
                candidate = index.by_norm.get(_norm(learned_entry[0]))
                if candidate is not None:
                    learned_hint = candidate
                    break

        # 4. Motor multi-sinal (typos + teclado QWERTY + fonética PT-BR + palavras invertidas)
        effective_query = q_clean_noise if len(_compact(q_clean_noise)) >= 3 else q_norm
        if len(_compact(effective_query)) >= 4 and effective_query not in BRAND_PREFIXES:
            ranked = self._score_candidates(index, effective_query)
            if ranked:
                best_score, best_entry = ranked[0]
                second_score = ranked[1][0] if len(ranked) > 1 else 0.0
                margin = best_score - second_score

                # 4a. Alta confiança com vencedor claro -> padroniza automaticamente
                #     (mas se o vencedor for a raiz de uma família com variantes como "Sultan",
                #     e o piloto digitou apenas 1 palavra com erro leve como "sultn", oferece a família)
                if best_score >= 0.83 and (margin >= 0.035 or best_score >= 0.94):
                    if len(tokens) == 1:
                        fam = self._find_family_matches(index, best_entry.norm)
                        if fam:
                            return VehicleResolution(
                                resolved_name=cleaned[:120],
                                needs_choice=True,
                                candidates=tuple(fam),
                            )
                    return VehicleResolution(resolved_name=best_entry.item.nome)

                # 4b. Empate técnico ou erro em família com variantes (ex.: "sultn", "elegi", "corvete")
                #     -> abre seleção rápida com os candidatos mais prováveis
                if best_score >= 0.72:
                    close_cutoff = max(0.66, best_score - 0.10)
                    shortlist = [
                        entry.item
                        for score, entry in ranked[:10]
                        if score >= close_cutoff
                    ]
                    if learned_hint is not None:
                        shortlist = [learned_hint] + [
                            c for c in shortlist if c.id != learned_hint.id
                        ]
                    if len(shortlist) >= 2:
                        return VehicleResolution(
                            resolved_name=cleaned[:120],
                            needs_choice=True,
                            candidates=tuple(shortlist),
                        )
                    if len(shortlist) == 1 and best_score >= 0.80:
                        return VehicleResolution(resolved_name=shortlist[0].nome)

        if learned_hint is not None:
            return VehicleResolution(
                resolved_name=cleaned[:120],
                needs_choice=True,
                candidates=(learned_hint,),
            )

        return VehicleResolution(resolved_name=cleaned[:120])

    async def resolve_canonical_name(self, guild_id: int, raw_input: str) -> str:
        """
        Padroniza o nome do veículo para o catálogo oficial quando há correspondência segura.
        Se for ambíguo (marca/família) ou um modelo novo fora do catálogo, preserva o texto limpo.
        """
        cleaned = " ".join((raw_input or "").split()).strip()
        if not cleaned:
            return cleaned

        q_norm = _norm(cleaned)
        q_comp = _compact(cleaned)
        if not q_comp:
            return cleaned[:120]

        index = await self._get_index(guild_id)

        # 1. Match direto na entrada original ou sem ruído RP
        direct = self._try_direct_match(index, q_norm)
        if direct is not None:
            return direct.nome

        q_clean_noise = _strip_rp_noise(q_norm)
        if q_clean_noise != q_norm:
            direct_clean = self._try_direct_match(index, q_clean_noise)
            if direct_clean is not None:
                return direct_clean.nome

        # 2. Motor multi-sinal de alta confiança
        effective_query = q_clean_noise if len(_compact(q_clean_noise)) >= 3 else q_norm
        if (
            len(_compact(effective_query)) >= 4
            and effective_query not in BRAND_PREFIXES
            and effective_query not in BRAND_SYNONYMS
        ):
            ranked = self._score_candidates(index, effective_query)
            if ranked:
                best_score, best_entry = ranked[0]
                second_score = ranked[1][0] if len(ranked) > 1 else 0.0
                margin = best_score - second_score
                if (
                    (best_score >= 0.83 and (margin >= 0.035 or best_score >= 0.94))
                    or (best_score >= 0.80 and margin >= 0.08)
                ):
                    return best_entry.item.nome

        return cleaned[:120]

    async def add_veiculos_batch(
        self,
        guild_id: int,
        nomes: Sequence[str],
        *,
        categoria: str = "Cidade",
        origem: str = "cidade",
    ) -> dict[str, object]:
        """Adiciona ou reativa 1 ou mais veículos em lote (sem limite de 25)."""
        await self.ensure_seeded(guild_id)

        cleaned_unique: list[str] = []
        seen_input: set[str] = set()
        for raw in nomes:
            nome = " ".join((raw or "").split()).strip()
            if not nome:
                continue
            if len(nome) > 120:
                raise ValueError(f"Nome do veículo muito longo (máx. 120 caracteres): `{nome[:40]}...`")
            key = _norm(nome)
            if key in seen_input:
                continue
            seen_input.add(key)
            cleaned_unique.append(nome)

        if not cleaned_unique:
            raise ValueError("Informe ao menos um veículo válido para cadastrar.")

        cat_clean = (" ".join((categoria or "").split()).strip() or "Cidade")[:60]
        origem_clean = origem if origem in {"cidade", "gta_nativo"} else "cidade"

        adicionados: list[str] = []
        reativados: list[str] = []
        ja_ativos: list[str] = []

        async with self.db.session() as session:
            existing_all = list(
                (
                    await session.scalars(
                        select(VeiculoCatalogo).where(VeiculoCatalogo.guild_id == guild_id)
                    )
                ).all()
            )
            by_norm = {_norm(v.nome): v for v in existing_all}

            for nome in cleaned_unique:
                key = _norm(nome)
                existing = by_norm.get(key)
                if existing is not None:
                    if existing.ativo:
                        ja_ativos.append(existing.nome)
                    else:
                        existing.ativo = True
                        existing.categoria = cat_clean
                        existing.origem = origem_clean
                        reativados.append(existing.nome)
                else:
                    obj = VeiculoCatalogo(
                        guild_id=guild_id,
                        nome=nome,
                        spawn=None,
                        categoria=cat_clean,
                        origem=origem_clean,
                        ativo=True,
                    )
                    session.add(obj)
                    by_norm[key] = obj
                    adicionados.append(nome)

            await session.flush()
            total_ativos = await session.scalar(
                select(func.count(VeiculoCatalogo.id)).where(
                    VeiculoCatalogo.guild_id == guild_id,
                    VeiculoCatalogo.ativo.is_(True),
                )
            )

        self._invalidate_cache(guild_id)
        return {
            "adicionados": adicionados,
            "reativados": reativados,
            "ja_ativos": ja_ativos,
            "total_ativos": int(total_ativos or 0),
        }

    async def edit_veiculo(
        self,
        guild_id: int,
        veiculo_id: int,
        novo_nome: str,
        *,
        categoria: Optional[str] = None,
    ) -> VeiculoCatalogo:
        nome = " ".join((novo_nome or "").split()).strip()
        if not nome:
            raise ValueError("O novo nome do veículo não pode ficar vazio.")
        if len(nome) > 120:
            raise ValueError("O nome do veículo deve ter no máximo 120 caracteres.")

        async with self.db.session() as session:
            item = await session.scalar(
                select(VeiculoCatalogo).where(
                    VeiculoCatalogo.guild_id == guild_id,
                    VeiculoCatalogo.id == veiculo_id,
                )
            )
            if item is None:
                raise ValueError("Veículo não encontrado.")

            conflict = await session.scalar(
                select(VeiculoCatalogo).where(
                    VeiculoCatalogo.guild_id == guild_id,
                    func.lower(VeiculoCatalogo.nome) == nome.lower(),
                    VeiculoCatalogo.id != veiculo_id,
                )
            )
            if conflict is not None:
                raise ValueError(f"Já existe um veículo cadastrado com o nome `{conflict.nome}`.")

            item.nome = nome
            if categoria is not None and categoria.strip():
                item.categoria = " ".join(categoria.split()).strip()[:60]
            await session.flush()
            self._invalidate_cache(guild_id)
            return item

    async def deactivate_veiculo(self, guild_id: int, veiculo_id: int) -> VeiculoCatalogo:
        async with self.db.session() as session:
            item = await session.scalar(
                select(VeiculoCatalogo).where(
                    VeiculoCatalogo.guild_id == guild_id,
                    VeiculoCatalogo.id == veiculo_id,
                )
            )
            if item is None:
                raise ValueError("Veículo não encontrado.")
            item.ativo = False
            await session.flush()
            self._invalidate_cache(guild_id)
            return item
