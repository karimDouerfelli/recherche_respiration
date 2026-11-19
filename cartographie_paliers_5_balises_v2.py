"""
========================================================================================
CARTOGRAPHIE PULMONAIRE PAR PALIERS - 5 BALISES NORDIC nRF52811
========================================================================================
Principe : les 5 balises forment une BARRETTE HORIZONTALE posee sur le thorax.
Elles enregistrent toutes les 5 EN MEME TEMPS pendant un palier, puis vous
deplacez la barrette d'un cran vers le bas et vous enregistrez le palier suivant.

        colonnes = les 5 balises (ordre fixe, de gauche a droite)
        lignes   = les positions successives de la barrette

                   HJ180   HJ2    HJ3    HJ4    HJ5
        Haut    [     ] [     ] [     ] [     ] [     ]   <- 1er enregistrement
        Milieu  [     ] [     ] [     ] [     ] [     ]   <- 2e, apres deplacement
        Bas     [     ] [     ] [     ] [     ] [     ]   <- 3e, apres deplacement

Deroulement d'un palier :
  1. Posez la barrette sur la ligne affichee en surbrillance.
  2. Verifiez les courbes en direct (les 5 doivent respirer proprement).
  3. [Espace] ou le bouton "Enregistrer" : les 5 voies sont capturees ensemble
     pendant 60 s, la ligne se remplit, les CSV sont ecrits.
  4. Le programme passe tout seul a la ligne suivante : deplacez la barrette.

Chaine de traitement identique a poumons-5pos.py :
    reechantillonnage 20 Hz -> filtre median 5 -> passe-bande 0.08-0.80 Hz
    -> aire sous la courbe pendant l'inspiration (creux -> pic), mediane des cycles

Fiabilite du rythme (ajout) :
    Compter les creux donne toujours un chiffre, meme sur du bruit pur. Le rythme
    est donc estime par autocorrelation, et il n'est affiche que si la periodicite
    depasse ce que la meme chaine produit sur du bruit pur (seuil calibre au
    demarrage par simulation). Sinon : "--" sur la voie, "?" sur la cellule.
    Un rythme commun aux 5 voies (moyenne des autocorrelations) est aussi calcule.

Canal Bluetooth et compteur de paquets (ajout, firmware "canal") :
    Une balise flashee avec main_canal.c expose une 2e caracteristique (0xFFF1) qui
    donne, pour chaque mesure, le RSSI, le canal Bluetooth (0 a 36) sur lequel il a
    ete mesure et un compteur de paquets. Le script s'y abonne quand elle existe ;
    sinon il lit l'ancienne caracteristique 2A37, comme avant. On peut donc melanger
    balises reflashees et balises d'origine. Les CSV gagnent alors les colonnes
    Canal et Compteur, et le bandeau du bas affiche les paquets perdus.

Commandes : [Espace] enregistrer / valider   [Fleches] changer de ligne
            [R] refaire la ligne courante    [S] capture PNG
            [Fermeture] sauvegarde de la session
Usage :
    python cartographie_paliers_5_balises_v2.py
    python cartographie_paliers_5_balises_v2.py --simu     (demonstration sans BLE)
========================================================================================
"""

import asyncio
from collections import deque
from functools import lru_cache
import os
import struct
import sys
import threading
import time

import matplotlib.pyplot as plt
import matplotlib.colors as mcolors
import numpy as np
import pandas as pd
from matplotlib.path import Path
from matplotlib.patches import PathPatch, Rectangle
from matplotlib.widgets import Button
from scipy.integrate import trapezoid
from scipy.signal import butter, filtfilt, find_peaks, medfilt

try:
    from bleak import BleakClient, BleakScanner
    BLEAK_DISPONIBLE = True
except ImportError:
    BLEAK_DISPONIBLE = False

# ======================================================================================
# 1. CONFIGURATION
# ======================================================================================
UUID_CHAR = "00002a37-0000-1000-8000-00805f9b34fb"     # RSSI seul (firmware d'origine)
UUID_CANAL = "0000fff1-0000-1000-8000-00805f9b34fb"    # RSSI + canal + compteur (firmware "canal")
CANAL_MAX = 36                # les canaux de donnees Bluetooth vont de 0 a 36

# L'ORDRE DE CETTE LISTE EST L'ORDRE DES COLONNES, DE GAUCHE A DROITE.
BALISES = [
    {"cle": "HJ180", "nom_ble": "HJ180_Respiration", "adresse": "DF:A8:C6:67:83:DF",
     "couleur": "#3987e5", "style": "-"},
    {"cle": "HJ2",   "nom_ble": "HJ2_Respiration",   "adresse": "F9:5A:51:2D:0D:C8",
     "couleur": "#d95926", "style": "--"},
    {"cle": "HJ3",   "nom_ble": "HJ3_Respiration",   "adresse": None,
     "couleur": "#199e70", "style": "-."},
    {"cle": "HJ4",   "nom_ble": "HJ4_Respiration",   "adresse": "E4:21:61:62:8E:BA",
     "couleur": "#c98500", "style": ":"},
    {"cle": "HJ5",   "nom_ble": "HJ5_Respiration",   "adresse": None,
     "couleur": "#d55181", "style": (0, (9, 2, 1, 2, 1, 2))},
]

# LES PALIERS, DE HAUT EN BAS. Ajoutez ou retirez des lignes librement :
# toute l'interface et les fichiers s'adaptent automatiquement.
LIGNES = [
    {"cle": "haut",   "nom": "Haut"},
    {"cle": "milieu", "nom": "Milieu"},
    {"cle": "bas",    "nom": "Bas"},
]

DUREE_ENREGISTREMENT = 60.0   # s, duree d'un palier (60 s = au moins 5 cycles meme a 6 resp/min)
DUREE_MINIMALE = 10.0         # s, en dessous l'enregistrement est refuse

FS_REEL = 40.0                # Hz, cadence nominale des balises
FS_CIBLE = 20.0               # Hz, reechantillonnage commun
BANDE_RESP = (0.08, 0.80)     # Hz, bande respiratoire (5 a 48 resp/min ; 0.15 effacait la respiration lente)
AGREGATION = "mediane"        # "mediane" ou "moyenne"

# Fiabilite du rythme : il n'est affiche que si la periodicite du signal depasse
# ce que la meme chaine de traitement produit sur du bruit pur.
CONFIANCE_BRUIT = 95          # percentile du bruit pur a depasser (95 ou 99)
DUREE_MIN_RYTHME = 20.0       # s, en dessous aucun rythme n'est estime (2 periodes a 6 resp/min)
N_SIMULATIONS_BRUIT = 400     # tirages de bruit pur pour calibrer le seuil

FENETRE_AFFICHAGE = 15.0      # s, largeur des courbes a l'ecran
FENETRE_ANALYSE = 30.0        # s, fenetre glissante pour l'apercu en direct
PERIODE_ANALYSE = 0.5         # s, cadence de recalcul de l'apercu
TAILLE_BUFFER = int(FS_REEL * 60.0)

ATTENTE_MAX_SECONDES = 45.0
MIN_BALISES = 1
MODE_STRICT = False
DELAI_ENTRE_CONNEXIONS = 1.2

REP_BASE = os.path.dirname(os.path.abspath(__file__))

C_GRILLE = "#252836"
C_TEXTE_DOUX = "#a8b2c1"

# ======================================================================================
# 2. ETAT PARTAGE
# ======================================================================================
cles_actives = []
temps_buf, rssi_buf, historiques, infos = {}, {}, {}, {}

verrou = threading.Lock()
is_running = True
mode_simu = False
t_debut = time.time()
message_scan = "Recherche des balises..."

# Enregistrement du palier en cours
enregistrement = {"actif": False, "t0": 0.0, "ligne": None, "donnees": {}}

# Resultats : aires[cle_ligne][cle_balise] = aire ; idem pour les frequences.
# rpms vaut None quand le rythme de la voie n'est pas distinguable du bruit.
aires = {l["cle"]: {} for l in LIGNES}
rpms = {l["cle"]: {} for l in LIGNES}
rpm_commun = {}               # rpm_commun[cle_ligne] = rythme commun aux voies, ou None

# Ligne courante (indice dans LIGNES), partagee avec le simulateur
ligne_courante = [0]


def _init_voie(cle):
    temps_buf[cle] = deque(maxlen=TAILLE_BUFFER)
    rssi_buf[cle] = deque(maxlen=TAILLE_BUFFER)
    historiques[cle] = []
    infos[cle] = {"nom": cle, "adresse": "-", "etat": "En attente", "total": 0,
                  "debit": 0.0, "aire_live": 0.0, "rpm_live": None,
                  "canal": False, "perdus": 0, "dernier_compteur": None}


# ======================================================================================
# 3. TRAITEMENT DU SIGNAL (formules identiques a poumons-5pos.py)
# ======================================================================================
def reechantillonner(t, x, fs=FS_CIBLE):
    t_uniq, idx = np.unique(t, return_index=True)
    x_uniq = np.asarray(x)[idx]
    if len(t_uniq) < 2 or t_uniq[-1] <= t_uniq[0]:
        return np.asarray(t), np.asarray(x)
    t_reg = np.arange(0, t_uniq[-1] - t_uniq[0], 1.0 / fs)
    return t_reg, np.interp(t_reg, t_uniq - t_uniq[0], x_uniq)


def filtre_passe_bande(data, lowcut=BANDE_RESP[0], highcut=BANDE_RESP[1],
                       fs=FS_CIBLE, order=3):
    nyq = 0.5 * fs
    b, a = butter(order, [lowcut / nyq, highcut / nyq], btype="band")
    return filtfilt(b, a, data)


def calculer_aire_inspiration(t, signal, fs=FS_CIBLE):
    """Aire sous la courbe pendant l'inspiration seule (creux -> pic)."""
    if len(signal) < int(fs * 3.5):
        return 0.0, [], []

    creux, _ = find_peaks(-signal, distance=int(fs * 1.5))
    aires_cycles, pics_indices = [], []

    for i in range(len(creux) - 1):
        a, b = creux[i], creux[i + 1]
        seg_t, seg_s = t[a:b + 1], signal[a:b + 1]
        ipic = int(np.argmax(seg_s))
        pics_indices.append(a + ipic)
        seg_t_inspi, seg_s_inspi = seg_t[:ipic + 1], seg_s[:ipic + 1]
        if len(seg_t_inspi) >= 2:
            aires_cycles.append(
                trapezoid(seg_s_inspi - seg_s_inspi[0], seg_t_inspi))

    if not aires_cycles:
        return 0.0, creux, pics_indices

    val = float(np.median(aires_cycles) if AGREGATION == "mediane"
                else np.mean(aires_cycles))
    return max(0.0, val), creux, pics_indices


def _chaine_filtrage(t_arr, y_arr):
    """Reechantillonnage -> filtre median -> passe-bande. Retourne (t, signal)."""
    t_reg, r_reg = reechantillonner(np.asarray(t_arr), np.asarray(y_arr), FS_CIBLE)
    if len(r_reg) < 25:
        return None, None
    return t_reg, filtre_passe_bande(medfilt(r_reg, kernel_size=5), fs=FS_CIBLE)


def _lags_respiratoires(fs=FS_CIBLE):
    """Decalages (en echantillons) correspondant a la bande respiratoire."""
    return int(fs / BANDE_RESP[1]), int(fs / BANDE_RESP[0])


def autocorrelation(sig, fs=FS_CIBLE):
    """Autocorrelation normalisee, du decalage 0 jusqu'a la plus longue periode."""
    _, k_max = _lags_respiratoires(fs)
    x = np.asarray(sig, dtype=float)
    x = x - x.mean()
    if len(x) <= k_max + 2 or not np.any(x):
        return None
    ac = np.correlate(x, x, "full")[len(x) - 1:len(x) + k_max + 1]
    return ac / ac[0]


@lru_cache(maxsize=None)
def _seuil_bruit_calcule(duree_s, n_voies):
    rng = np.random.default_rng(2026)
    k_min, k_max = _lags_respiratoires()
    t = np.arange(0.0, duree_s, 1.0 / FS_REEL)
    maxima = []
    for _ in range(N_SIMULATIONS_BRUIT):
        acs = []
        for _ in range(n_voies):
            bruit = np.round(-60.0 + 3.0 * rng.standard_normal(len(t)))
            _, sig = _chaine_filtrage(t, bruit)
            acs.append(autocorrelation(sig))
        maxima.append(np.mean(acs, axis=0)[k_min:k_max + 1].max())
    return float(np.percentile(maxima, CONFIANCE_BRUIT))


def seuil_bruit(duree_s, n_voies=1):
    """Hauteur d'autocorrelation que du bruit pur n'atteint que rarement.

    Calibre par simulation : bruit blanc quantifie a 1 dB, passe dans la meme
    chaine que les mesures. Le seuil depend de la duree analysee (arrondie a 5 s
    par defaut, donc legerement severe) et du nombre de voies moyennees.
    """
    duree = int(max(10, 5 * (duree_s // 5)))
    return _seuil_bruit_calcule(duree, int(n_voies))


def rythme_depuis_autocorr(ac, seuil, fs=FS_CIBLE):
    """Rythme (resp/min) = premier maximum local de l'autocorrelation au-dessus
    du seuil, c'est-a-dire la periode la plus courte credible. None sinon."""
    if ac is None:
        return None
    k_min, _ = _lags_respiratoires(fs)
    maxima, _ = find_peaks(ac)
    for k in maxima:
        if k >= k_min and ac[k] > seuil:
            return 60.0 * fs / k
    return None


def rythme_fiable(sig, fs=FS_CIBLE):
    """Rythme d'une voie, ou None s'il n'est pas distinguable du bruit."""
    duree = len(sig) / fs
    if duree < DUREE_MIN_RYTHME:
        return None
    return rythme_depuis_autocorr(autocorrelation(sig, fs), seuil_bruit(duree, 1), fs)


def rythme_commun(signaux, fs=FS_CIBLE):
    """Rythme commun a plusieurs voies enregistrees en meme temps.

    Une personne n'a qu'un rythme respiratoire : on moyenne les autocorrelations
    des voies (le bruit se moyenne, la periodicite commune reste), puis on
    applique le seuil calibre pour ce nombre de voies. None si rien ne ressort.
    """
    signaux = [s for s in signaux if s is not None
               and len(s) / fs >= DUREE_MIN_RYTHME]
    acs = [a for a in (autocorrelation(s, fs) for s in signaux) if a is not None]
    if not acs:
        return None
    duree = min(len(s) for s in signaux) / fs
    return rythme_depuis_autocorr(np.mean(acs, axis=0),
                                  seuil_bruit(duree, len(acs)), fs)


def analyser_segment(t_arr, y_arr):
    """Chaine complete sur un segment entier. Retourne (t, signal, aire, rpm).

    rpm vaut None quand la periodicite n'est pas distinguable du bruit.
    """
    if len(t_arr) < int(FS_REEL * 4.0):
        return None, None, 0.0, None

    t_reg, r_reg = reechantillonner(np.asarray(t_arr), np.asarray(y_arr), FS_CIBLE)
    if len(r_reg) < 25:
        return None, None, 0.0, None

    r_propre = medfilt(r_reg, kernel_size=5)
    try:
        sig = filtre_passe_bande(r_propre, fs=FS_CIBLE)
    except Exception:
        return None, None, 0.0, None

    aire, creux, _ = calculer_aire_inspiration(t_reg, sig, FS_CIBLE)

    # Le comptage des creux donnait un chiffre meme sur du bruit pur :
    # le rythme vient maintenant de l'autocorrelation, avec un seuil.
    rpm = rythme_fiable(sig, FS_CIBLE)

    return t_reg, sig, aire, rpm


def analyser_fenetre(t_arr, y_arr):
    """Apercu en direct : meme chaine, sur la fenetre glissante."""
    if len(t_arr) < int(FS_REEL * 4.0):
        return None, None, 0.0, None
    masque = t_arr >= (t_arr[-1] - FENETRE_ANALYSE)
    t_sig, sig, aire, rpm = analyser_segment(t_arr[masque], y_arr[masque])
    if t_sig is None:
        return None, None, 0.0, None
    return t_arr[masque][0] + t_sig, sig, aire, rpm


# ======================================================================================
# 4. GEOMETRIE DES POUMONS
# ======================================================================================
Y_BASE, Y_APEX = 1.30, 9.30
Y_GRILLE = (0.55, 9.95)        # etendue verticale occupee par la grille


def _largeur_poumon(y):
    return 3.15 * np.clip(1.0 - ((y - 3.2) / 7.4) ** 2, 1e-6, None) ** 0.95


def _bord_interne(y):
    t = np.clip((y - Y_BASE) / (Y_APEX - Y_BASE), 0.0, 1.0)
    return 0.10 + 0.40 * t ** 1.25


def _lobe(cote, n=240):
    """Contour d'un poumon, symetrique (pas d'encoche : orientation inconnue)."""
    y_int = np.linspace(Y_BASE, Y_APEX, n)
    x_int = _bord_interne(y_int)

    w_apex = _largeur_poumon(Y_APEX)
    cx = x_int[-1] + w_apex / 2.0
    ang = np.linspace(np.pi, 0.0, 48)
    x_apex = cx + (w_apex / 2.0) * np.cos(ang)
    y_apex = Y_APEX + (w_apex / 2.0) * 0.8 * np.sin(ang)

    y_ext = np.linspace(Y_APEX, 0.62, n)
    x_ext = _bord_interne(y_ext) + _largeur_poumon(y_ext)

    u = np.linspace(0.0, 1.0, 64)
    x_dia = x_ext[-1] + u * (x_int[0] - x_ext[-1])
    y_dia = (y_ext[-1] + (y_int[0] - y_ext[-1]) * u ** 1.7
             + 0.26 * np.sin(np.pi * u))

    xs = np.concatenate([x_int, x_apex, x_ext, x_dia])
    ys = np.concatenate([y_int, y_apex, y_ext, y_dia])
    return np.column_stack([cote * xs, ys])


def chemin_poumons():
    verts, codes = [], []
    for cote in (-1, 1):
        lobe = _lobe(cote)
        verts.extend(lobe.tolist())
        verts.append(lobe[0].tolist())
        codes.extend([Path.MOVETO] + [Path.LINETO] * (len(lobe) - 1)
                     + [Path.CLOSEPOLY])
    return Path(np.array(verts), codes)


def colormap_inspiration():
    """Rampe sequentielle sombre -> clair : l'aire est une magnitude, pas un ecart."""
    return mcolors.LinearSegmentedColormap.from_list(
        "inspiration", ["#161a24", "#1b4a6e", "#1d7fa8", "#35b3b0", "#9ee493"])


def _point_lisible(path, x0, y0, w, h):
    """Ou poser le chiffre d'une cellule pour qu'il tombe sur sa couleur.

    Au niveau de l'apex, les colonnes exterieures ne touchent le poumon que sur
    un bord : un chiffre pose au centre de la cellule flotterait sur le fond.
    La colonne centrale, elle, a du poumon de part et d'autre du mediastin :
    le centre y reste le bon choix.
    """
    cx, cy = x0 + w / 2.0, y0 + h / 2.0
    if path.contains_point((cx, cy)):
        return cx, cy

    xs = np.linspace(x0 + 0.04 * w, x0 + 0.96 * w, 26)
    ys = np.linspace(y0 + 0.12 * h, y0 + 0.88 * h, 26)
    pts = np.array([[x, y] for x in xs for y in ys])
    dedans = pts[path.contains_points(pts)]
    if len(dedans) < 6:
        return cx, cy

    n_gauche = int((dedans[:, 0] < cx).sum())
    n_droite = int((dedans[:, 0] > cx).sum())
    if n_gauche > 3 and n_droite > 3:
        return cx, cy        # cas du mediastin : on reste au centre de la colonne

    cote = dedans[dedans[:, 0] < cx] if n_gauche >= n_droite \
        else dedans[dedans[:, 0] > cx]
    return float(np.median(cote[:, 0])), float(np.median(cote[:, 1]))


# ======================================================================================
# 5. ACQUISITION
# ======================================================================================
def _identifier(nom, adresse, cibles, deja_pris):
    nom_l = (nom or "").lower()
    adresse_u = (adresse or "").upper()
    for b in cibles:
        if b["cle"] not in deja_pris and b["adresse"] \
                and adresse_u == b["adresse"].upper():
            return b["cle"]
    for b in cibles:
        if b["cle"] not in deja_pris and nom_l == b["nom_ble"].lower():
            return b["cle"]
    for b in cibles:
        if b["cle"] not in deja_pris and b["cle"].lower() in nom_l:
            return b["cle"]
    return None


def decoder_paquet_canal(data):
    """Paquet de la caracteristique 0xFFF1 : [RSSI int8][canal][compteur uint16].

    Retourne (rssi, canal, compteur), ou None si le paquet n'a pas 4 octets.
    canal vaut None quand la balise signale "pas de nouvelle mesure" (0xFE).
    """
    if len(data) != 4:
        return None
    rssi = struct.unpack("<b", bytes(data[0:1]))[0]
    canal = data[1] if data[1] <= CANAL_MAX else None
    compteur = data[2] | (data[3] << 8)
    return rssi, canal, compteur


def _ajouter(cle, rssi, canal=None, compteur=None):
    t_abs = time.time()
    t_rel = t_abs - t_debut
    with verrou:
        temps_buf[cle].append(t_rel)
        rssi_buf[cle].append(rssi)
        historiques[cle].append((t_abs, t_rel, rssi, canal, compteur))
        infos[cle]["total"] += 1
        if compteur is not None:
            # Un saut dans la numerotation = des paquets perdus en route
            precedent = infos[cle]["dernier_compteur"]
            if precedent is not None:
                saut = (compteur - precedent) % 65536
                if 1 < saut < 2000:
                    infos[cle]["perdus"] += saut - 1
            infos[cle]["dernier_compteur"] = compteur
        if enregistrement["actif"]:
            enregistrement["donnees"].setdefault(cle, []).append((t_rel, rssi, canal))


def worker_bluetooth(cibles):
    global message_scan

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    async def client_module(cle, dev, index):
        invalides = [0]

        def notification_cb(sender, data):
            if len(data) != 4:
                invalides[0] += 1
                return
            val = struct.unpack("<i", data)[0]
            if val < -120 or val >= 0:        # garde-fou RSSI plausible
                with verrou:
                    if not rssi_buf[cle]:
                        return
                    val = rssi_buf[cle][-1]
            _ajouter(cle, val)

        def notification_canal_cb(sender, data):
            paquet = decoder_paquet_canal(data)
            if paquet is None:
                invalides[0] += 1
                return
            val, canal, compteur = paquet
            if val < -120 or val >= 0:        # garde-fou RSSI plausible
                with verrou:
                    if not rssi_buf[cle]:
                        return
                    val = rssi_buf[cle][-1]
                canal = None
            _ajouter(cle, val, canal, compteur)

        await asyncio.sleep(index * DELAI_ENTRE_CONNEXIONS)

        while is_running:
            try:
                with verrou:
                    infos[cle]["etat"] = "Connexion..."
                print(f"[BLE] Connexion a {cle} [{dev.address}]...")
                async with BleakClient(dev, timeout=15.0) as client:
                    # Firmware "canal" si la caracteristique 0xFFF1 existe, sinon l'ancien
                    avec_canal = client.services.get_characteristic(UUID_CANAL) is not None
                    uuid_actif = UUID_CANAL if avec_canal else UUID_CHAR
                    with verrou:
                        infos[cle]["etat"] = "Connectee"
                        infos[cle]["canal"] = avec_canal
                        infos[cle]["dernier_compteur"] = None
                    print(f"[OK] {cle} connectee "
                          f"({'RSSI + canal + compteur' if avec_canal else 'RSSI seul'}).")
                    await client.start_notify(
                        uuid_actif,
                        notification_canal_cb if avec_canal else notification_cb)
                    while is_running and client.is_connected:
                        await asyncio.sleep(0.08)
                    try:
                        await client.stop_notify(uuid_actif)
                    except Exception:
                        pass
                if not is_running:
                    with verrou:
                        infos[cle]["etat"] = "Terminee"
                    if invalides[0]:
                        print(f"[NOTE] {cle} : {invalides[0]} paquet(s) ignore(s).")
                    return
                with verrou:
                    infos[cle]["etat"] = "Perdue"
            except Exception as e:
                if not is_running:
                    return
                with verrou:
                    infos[cle]["etat"] = "Deconnectee"
                print(f"[ATTENTION] {cle} : {e}. Nouvelle tentative dans 2 s...")
                await asyncio.sleep(2.0)

    async def scan_et_connexion():
        global message_scan

        trouvees = {}
        t0 = time.time()
        while is_running:
            try:
                vus = await BleakScanner.discover(timeout=3.5, return_adv=True)
            except Exception as e:
                print(f"[SCAN] Erreur temporaire : {e}")
                await asyncio.sleep(1.0)
                continue

            for dev, adv in sorted(vus.values(), key=lambda t: -t[1].rssi):
                nom = adv.local_name or dev.name or ""
                cle = _identifier(nom, dev.address, cibles, trouvees)
                if cle and cle not in trouvees:
                    trouvees[cle] = (dev, nom or f"{cle}_Respiration")
                    print(f"  --> [TROUVEE] {cle} : {nom} [{dev.address}] "
                          f"{adv.rssi} dBm")

            manquantes = [b["cle"] for b in cibles if b["cle"] not in trouvees]
            with verrou:
                message_scan = (f"Scan : {len(trouvees)}/{len(cibles)} balises. "
                                f"Absentes : {', '.join(manquantes) or 'aucune'}")
            if not manquantes:
                break
            ecoule = time.time() - t0
            if not MODE_STRICT and ecoule >= ATTENTE_MAX_SECONDES:
                if len(trouvees) >= MIN_BALISES:
                    print(f"[INFO] Demarrage avec {len(trouvees)} balise(s). "
                          f"Absentes : {', '.join(manquantes)}")
                    break
                print("[ERREUR] Aucune balise detectee.")
                return
            print(f"[SCAN] En attente ({ecoule:.0f}s) : {', '.join(manquantes)}")
            await asyncio.sleep(1.5)

        if not is_running or not trouvees:
            return

        ordre = [b["cle"] for b in cibles if b["cle"] in trouvees]
        with verrou:
            for c in ordre:
                dev, nom = trouvees[c]
                infos[c]["nom"] = nom
                infos[c]["adresse"] = dev.address
            cles_actives.extend(ordre)
            message_scan = f"{len(ordre)} balise(s) connectee(s)"

        await asyncio.gather(*[
            client_module(c, trouvees[c][0], i) for i, c in enumerate(ordre)
        ])

    try:
        loop.run_until_complete(scan_et_connexion())
    finally:
        loop.close()


def worker_simulation(cibles):
    """Demonstration sans Bluetooth. L'amplitude depend de la ligne courante,
    pour que deplacer la barrette change visiblement les mesures."""
    global message_scan
    ordre = [b["cle"] for b in cibles]
    with verrou:
        cles_actives.extend(ordre)
        for c in ordre:
            infos[c]["etat"] = "Simulation"
            infos[c]["adresse"] = "simulation"
            infos[c]["canal"] = True
        message_scan = "MODE SIMULATION (aucune mesure reelle)"

    rng = np.random.default_rng(12)
    # Profil par ligne : le haut respire moins que le bas (profil plausible)
    profils = {
        0: [1.6, 1.3, 0.8, 1.2, 1.5],
        1: [2.6, 2.1, 1.1, 1.9, 2.4],
        2: [3.2, 2.8, 1.5, 2.5, 3.0],
    }
    niveau = dict(zip(ordre, [-58, -62, -66, -70, -64]))
    rpm = dict(zip(ordre, [14.0, 14.0, 15.0, 13.5, 14.0]))

    k = 0
    while is_running:
        t_rel = k / FS_REEL
        prof = profils.get(ligne_courante[0], profils[1])
        for i, c in enumerate(ordre):
            amp = prof[i] if i < len(prof) else 2.0
            val = (niveau[c]
                   + amp * np.sin(2 * np.pi * rpm[c] / 60.0 * t_rel + i * 0.6)
                   + 0.25 * np.sin(2 * np.pi * 1.2 * t_rel)
                   + rng.normal(0, 0.4))
            _ajouter(c, int(round(val)), int(rng.integers(0, CANAL_MAX + 1)), k % 65536)
        k += 1
        time.sleep(1.0 / FS_REEL)


# ======================================================================================
# 6. PERSISTANCE
# ======================================================================================
def fichier_cellule(cle_ligne, cle_balise):
    return os.path.join(REP_BASE, f"zone_{cle_ligne}_{cle_balise.lower()}.csv")


def charger_grille():
    """Relit les paliers deja enregistres pour reprendre une session."""
    reprises = 0
    for l in LIGNES:
        signaux = []
        for b in BALISES:
            chemin = fichier_cellule(l["cle"], b["cle"])
            if not os.path.exists(chemin):
                continue
            try:
                df = pd.read_csv(chemin)
                t = df["Timestamp"].values.astype(float)
                r = df["RSSI"].values.astype(float)
                _, sig, aire, rpm = analyser_segment(t - t[0], r)
                if aire > 0:
                    aires[l["cle"]][b["cle"]] = aire
                    rpms[l["cle"]][b["cle"]] = rpm
                    signaux.append(sig)
                    reprises += 1
            except Exception as e:
                print(f"[NOTE] '{os.path.basename(chemin)}' illisible : {e}")
        if signaux:
            rpm_commun[l["cle"]] = rythme_commun(signaux)
    if reprises:
        print(f"[REPRISE] {reprises} cellule(s) rechargee(s) depuis les CSV "
              f"existants.")
    return reprises


def sauver_tout():
    avec = [c for c in cles_actives if historiques.get(c)]
    print("\n" + "=" * 74)
    print("SAUVEGARDE DE LA SESSION")
    print("=" * 74)

    # Flux bruts complets, toutes voies
    for c in avec:
        df = pd.DataFrame(historiques[c],
                          columns=["Timestamp", "Temps_s", "RSSI", "Canal", "Compteur"])
        if df["Compteur"].isna().all():
            # Balise au firmware d'origine : meme fichier qu'avant
            df = df[["Timestamp", "Temps_s", "RSSI"]]
        else:
            df["Canal"] = df["Canal"].astype("Int64")
            df["Compteur"] = df["Compteur"].astype("Int64")
            recus = len(df)
            perdus = infos[c]["perdus"]
            print(f"  -> {c:<6} : {perdus} paquet(s) perdu(s) sur {recus + perdus} "
                  f"({100.0 * perdus / max(1, recus + perdus):.2f} %)")
        chemin = os.path.join(REP_BASE, f"session_{c.lower()}_brute.csv")
        df.to_csv(chemin, index=False)
        print(f"  -> Flux complet {c:<6} : '{os.path.basename(chemin)}' "
              f"({len(df)} echantillons)")

    # Tableau recapitulatif de la grille
    lignes_tab = []
    for l in LIGNES:
        for b in BALISES:
            aire = aires[l["cle"]].get(b["cle"])
            if aire is None:
                continue
            rpm = rpms[l["cle"]].get(b["cle"])
            lignes_tab.append({
                "Ligne": l["nom"], "Balise": b["cle"],
                "Aire_inspiration": round(aire, 4),
                "Resp_par_min": round(rpm, 2) if rpm else None,
                "Rythme_fiable": bool(rpm),
                "Resp_commune_par_min": (round(rpm_commun[l["cle"]], 2)
                                         if rpm_commun.get(l["cle"]) else None),
            })

    if lignes_tab:
        df = pd.DataFrame(lignes_tab)
        chemin = os.path.join(REP_BASE, "cartographie_grille.csv")
        df.to_csv(chemin, index=False)
        print(f"\n  -> Grille complete : 'cartographie_grille.csv'")

        # Vue en tableau croise, plus lisible pour l'analyse
        pivot = df.pivot(index="Ligne", columns="Balise", values="Aire_inspiration")
        pivot = pivot.reindex([l["nom"] for l in LIGNES])
        pivot = pivot.reindex(columns=[b["cle"] for b in BALISES])
        chemin_p = os.path.join(REP_BASE, "cartographie_matrice.csv")
        pivot.to_csv(chemin_p)
        print(f"  -> Matrice lignes x colonnes : 'cartographie_matrice.csv'\n")
        print(pivot.to_string())
    else:
        print("\n  [NOTE] Aucun palier enregistre.")
    print("=" * 74)


# ======================================================================================
# 7. INTERFACE
# ======================================================================================
def lancer(cibles):
    global is_running

    for b in cibles:
        _init_voie(b["cle"])

    print("[INIT] Calibrage du seuil de bruit (quelques secondes)...")
    for duree in sorted({20, 25, 30, int(5 * (DUREE_ENREGISTREMENT // 5))}):
        for n in sorted({1, len(cibles)}):
            seuil_bruit(duree, n)
    print(f"[INIT] Seuil d'autocorrelation sur {DUREE_ENREGISTREMENT:.0f} s : "
          f"{seuil_bruit(DUREE_ENREGISTREMENT, 1):.2f} pour une voie, "
          f"{seuil_bruit(DUREE_ENREGISTREMENT, len(cibles)):.2f} pour "
          f"{len(cibles)} voies moyennees.")

    charger_grille()

    worker = worker_simulation if (mode_simu or not BLEAK_DISPONIBLE) \
        else worker_bluetooth
    threading.Thread(target=worker, args=(cibles,), daemon=True).start()

    plt.style.use("dark_background")
    plt.ion()
    fig = plt.figure(figsize=(16, 9))
    fig.canvas.manager.set_window_title(
        "Cartographie Pulmonaire par Paliers - 5 Balises nRF52811")
    gs = fig.add_gridspec(3, 2, width_ratios=[1.0, 1.06],
                          left=0.055, right=0.995, top=0.925, bottom=0.115,
                          wspace=0.12, hspace=0.42)

    # ---------------- Panneaux de gauche ----------------------------------------
    ax_rssi = fig.add_subplot(gs[0, 0])
    ax_rssi.set_title("1. Signaux radio bruts en direct (RSSI)",
                      fontsize=11, fontweight="bold", pad=6)
    ax_rssi.set_ylabel("RSSI (dBm)", fontsize=9)
    ax_rssi.grid(True, color=C_GRILLE, linestyle="--", alpha=0.7)

    ax_resp = fig.add_subplot(gs[1, 0], sharex=ax_rssi)
    TITRE_RESP = (f"2. Ondes respiratoires filtrees "
                  f"({BANDE_RESP[0]} - {BANDE_RESP[1]} Hz)")
    ax_resp.set_title(TITRE_RESP, fontsize=11, fontweight="bold", pad=6)
    ax_resp.set_ylabel("Amplitude (dB)", fontsize=9)
    ax_resp.set_xlabel("Temps ecoule (secondes)", fontsize=9)
    ax_resp.grid(True, color=C_GRILLE, linestyle="--", alpha=0.7)

    GABARIT = "HJ180  -100 dBm  00.0 resp/min"
    police = {"family": "monospace", "size": 8.5}
    lignes_rssi, lignes_resp = {}, {}
    for b in cibles:
        c = b["cle"]
        (lignes_rssi[c],) = ax_rssi.plot([], [], color=b["couleur"], ls=b["style"],
                                         lw=1.6, label=GABARIT)
        (lignes_resp[c],) = ax_resp.plot([], [], color=b["couleur"], ls=b["style"],
                                         lw=2.0, label=GABARIT)
    leg1 = ax_rssi.legend(loc="upper left", framealpha=0.75, ncol=2,
                          prop=police, labelspacing=0.25, borderpad=0.4)
    leg2 = ax_resp.legend(loc="upper left", framealpha=0.75, ncol=2,
                          prop=police, labelspacing=0.25, borderpad=0.4)

    ax_bar = fig.add_subplot(gs[2, 0])
    ax_bar.set_title("3. Aire d'inspiration en direct (apercu avant enregistrement)",
                     fontsize=11, fontweight="bold", pad=6)
    ax_bar.set_ylabel("Aire (dB.s)", fontsize=9)
    ax_bar.grid(True, axis="y", color=C_GRILLE, linestyle="--", alpha=0.7)
    positions = np.arange(len(cibles))
    barres = ax_bar.bar(positions, [0] * len(cibles),
                        color=[b["couleur"] for b in cibles], width=0.62)
    ax_bar.set_xticks(positions)
    ax_bar.set_xticklabels([b["cle"] for b in cibles], fontsize=9)
    ax_bar.set_ylim(0, 1.0)
    etiq_barres = [ax_bar.text(i, 0, "--", ha="center", va="bottom", fontsize=8.5,
                               color=C_TEXTE_DOUX, fontfamily="monospace")
                   for i in positions]

    # ---------------- Cartographie ----------------------------------------------
    ax_map = fig.add_subplot(gs[:, 1])
    ax_map.set_title("4. Cartographie par paliers (aire d'inspiration normalisee)",
                     fontsize=12, fontweight="bold", pad=10)
    ax_map.set_xlim(-4.9, 4.2)
    ax_map.set_ylim(-1.9, 11.5)
    ax_map.set_aspect("equal")
    ax_map.axis("off")

    cmap = colormap_inspiration()
    norm = mcolors.Normalize(vmin=0.0, vmax=1.0)
    poumons = chemin_poumons()

    ax_map.add_patch(PathPatch(poumons, facecolor="#14161d", edgecolor="none",
                               zorder=1))

    x_gauche, x_droite = -3.45, 3.45
    largeur_col = (x_droite - x_gauche) / len(cibles)
    y_bas, y_haut = Y_GRILLE
    hauteur_ligne = (y_haut - y_bas) / len(LIGNES)

    cellules, textes_cellules, cadres = {}, {}, {}
    for il, l in enumerate(LIGNES):
        # Ligne 0 en haut : on part du haut de la grille
        y0 = y_haut - (il + 1) * hauteur_ligne
        cy = y0 + hauteur_ligne / 2.0

        for ic, b in enumerate(cibles):
            x0 = x_gauche + ic * largeur_col
            cx = x0 + largeur_col / 2.0
            cle = (l["cle"], b["cle"])

            rect = Rectangle((x0, y0), largeur_col, hauteur_ligne,
                             facecolor="#1a1d26", edgecolor="none", zorder=2)
            ax_map.add_patch(rect)
            rect.set_clip_path(poumons, ax_map.transData)
            cellules[cle] = rect

            cadre = Rectangle((x0, y0), largeur_col, hauteur_ligne,
                              facecolor="none", edgecolor="#2b323f", lw=1.0,
                              zorder=5)
            ax_map.add_patch(cadre)
            cadre.set_clip_path(poumons, ax_map.transData)
            cadres[cle] = cadre

            tx, ty = _point_lisible(poumons, x0, y0, largeur_col, hauteur_ligne)
            textes_cellules[cle] = ax_map.text(
                tx, ty, "--", ha="center", va="center", fontsize=9.5,
                fontweight="bold", color="#5b6475", fontfamily="monospace",
                zorder=6, bbox=dict(facecolor="#06070a", alpha=0.6,
                                    edgecolor="none", boxstyle="round,pad=0.18"))

        # Etiquette de ligne, a gauche des poumons
        ax_map.text(-4.75, cy, l["nom"], ha="left", va="center", fontsize=10,
                    color=C_TEXTE_DOUX, fontweight="bold", zorder=6)

    # Cadre epais de la ligne active
    cadre_actif = Rectangle((x_gauche, y_bas), x_droite - x_gauche, hauteur_ligne,
                            facecolor="none", edgecolor="#ffd166", lw=2.6,
                            zorder=8)
    ax_map.add_patch(cadre_actif)

    ax_map.add_patch(PathPatch(poumons, facecolor="none", edgecolor="#8e9bb0",
                               lw=2.0, zorder=7))

    # Noms des balises au-dessus des colonnes
    for ic, b in enumerate(cibles):
        cx = x_gauche + ic * largeur_col + largeur_col / 2.0
        ax_map.text(cx, 10.35, b["cle"], ha="center", va="bottom", fontsize=10,
                    color=b["couleur"], fontweight="bold")
    ax_map.text(0, 11.0, "Barrette de 5 capteurs, de gauche a droite",
                ha="center", va="center", fontsize=8, color=C_TEXTE_DOUX)
    ax_map.text(0, -0.35, "?  =  periodicite non distinguable du bruit "
                "(valeur a ne pas interpreter)",
                ha="center", va="center", fontsize=8, color=C_TEXTE_DOUX)

    # Barre de progression de l'enregistrement
    fond_prog = Rectangle((x_gauche, -1.35), x_droite - x_gauche, 0.42,
                          facecolor="#191d26", edgecolor="#2b323f", lw=1.0)
    ax_map.add_patch(fond_prog)
    barre_prog = Rectangle((x_gauche, -1.35), 0.0, 0.42, facecolor="#e05c5c",
                           edgecolor="none")
    ax_map.add_patch(barre_prog)
    txt_prog = ax_map.text(0, -1.14, "", ha="center", va="center", fontsize=8,
                           color="#ffffff", fontfamily="monospace", zorder=3)

    sm = plt.cm.ScalarMappable(cmap=cmap, norm=norm)
    sm.set_array([])
    cbar = fig.colorbar(sm, ax=ax_map, orientation="horizontal",
                        fraction=0.036, pad=0.02, aspect=42)
    cbar.set_label("Aire d'inspiration normalisee sur l'ensemble de la grille",
                   color="white", fontsize=8.5)
    cbar.ax.xaxis.set_tick_params(color="white", labelsize=8)

    texte_statut = fig.text(0.5, 0.962, "Initialisation...", color="#ffd166",
                            fontsize=11, ha="center", fontweight="bold",
                            fontfamily="monospace")
    texte_bas = fig.text(0.012, 0.018, "", fontsize=8.5, fontfamily="monospace",
                         color=C_TEXTE_DOUX)

    # ---------------- Boutons ----------------------------------------------------
    ax_b1 = fig.add_axes([0.075, 0.035, 0.17, 0.047])
    btn_rec = Button(ax_b1, "Enregistrer ce palier", color="#1f4d7a",
                     hovercolor="#2b6ba8")
    ax_b2 = fig.add_axes([0.265, 0.035, 0.115, 0.047])
    btn_prec = Button(ax_b2, "Ligne prec.", color="#2a3140", hovercolor="#3c4658")
    ax_b3 = fig.add_axes([0.395, 0.035, 0.115, 0.047])
    btn_suiv = Button(ax_b3, "Ligne suiv.", color="#2a3140", hovercolor="#3c4658")
    ax_b4 = fig.add_axes([0.525, 0.035, 0.135, 0.047])
    btn_refaire = Button(ax_b4, "Refaire la ligne", color="#4a2a2a",
                         hovercolor="#6b3a3a")
    ax_b5 = fig.add_axes([0.675, 0.035, 0.115, 0.047])
    btn_capture = Button(ax_b5, "Capture PNG", color="#2a3140", hovercolor="#3c4658")

    def ligne_active():
        return LIGNES[ligne_courante[0]]

    def aller_a(idx):
        if enregistrement["actif"]:
            print("[REFUS] Enregistrement en cours : validez-le d'abord.")
            return
        ligne_courante[0] = idx % len(LIGNES)
        print(f"[LIGNE] Palier actif : {ligne_active()['nom']}")

    def demarrer_enregistrement():
        with verrou:
            enregistrement["donnees"] = {b["cle"]: [] for b in cibles}
            enregistrement["ligne"] = ligne_active()["cle"]
            enregistrement["t0"] = time.time()
            enregistrement["actif"] = True
        btn_rec.label.set_text("Valider maintenant")
        btn_rec.color = "#8c2f2f"
        print(f"\n[ENREGISTREMENT] Palier '{ligne_active()['nom']}' demarre "
              f"({DUREE_ENREGISTREMENT:.0f} s, {len(cles_actives)} voies)...")

    def terminer_enregistrement(force=False):
        with verrou:
            if not enregistrement["actif"]:
                return
            duree = time.time() - enregistrement["t0"]
            if force and duree < DUREE_MINIMALE:
                print(f"[REFUS] Seulement {duree:.1f} s enregistrees "
                      f"({DUREE_MINIMALE:.0f} s minimum). Enregistrement poursuivi.")
                return
            enregistrement["actif"] = False
            cle_ligne = enregistrement["ligne"]
            paquets = {c: list(v) for c, v in enregistrement["donnees"].items()}

        btn_rec.label.set_text("Enregistrer ce palier")
        btn_rec.color = "#1f4d7a"

        nom_ligne = next(l["nom"] for l in LIGNES if l["cle"] == cle_ligne)
        print(f"[ENREGISTREMENT] Palier '{nom_ligne}' termine ({duree:.1f} s) :")

        retenues, fiables, signaux = 0, 0, []
        for b in cibles:
            c = b["cle"]
            paquet = paquets.get(c, [])
            if len(paquet) < int(FS_REEL * DUREE_MINIMALE * 0.5):
                print(f"    {c:<6} : seulement {len(paquet)} echantillons, ignore")
                continue
            t = np.array([p[0] for p in paquet])
            r = np.array([p[1] for p in paquet], dtype=float)
            _, sig, aire, rpm = analyser_segment(t - t[0], r)
            if aire <= 0:
                print(f"    {c:<6} : aucun cycle respiratoire exploitable, ignore")
                continue
            aires[cle_ligne][c] = aire
            rpms[cle_ligne][c] = rpm
            signaux.append(sig)
            fiables += 1 if rpm else 0
            df_zone = pd.DataFrame({"Timestamp": t, "RSSI": r})
            canaux = [p[2] for p in paquet]
            if any(x is not None for x in canaux):
                df_zone["Canal"] = pd.array(canaux, dtype="Int64")
            df_zone.to_csv(fichier_cellule(cle_ligne, c), index=False)
            retenues += 1
            print(f"    {c:<6} : aire {aire:6.3f} dB.s | "
                  f"{rpm:5.1f} resp/min | {len(paquet)} echantillons"
                  if rpm else
                  f"    {c:<6} : aire {aire:6.3f} dB.s | rythme non distinguable "
                  f"du bruit | {len(paquet)} echantillons")

        rpm_commun[cle_ligne] = rythme_commun(signaux)
        commun = rpm_commun[cle_ligne]
        print(f"  -> {retenues}/{len(cibles)} voie(s) retenue(s), "
              f"CSV ecrits (zone_{cle_ligne}_*.csv)")
        print(f"  -> Rythme fiable sur {fiables}/{retenues} voie(s) | rythme commun : "
              + (f"{commun:.1f} resp/min" if commun else "signal insuffisant"))

        # Passage automatique au palier suivant
        idx = next(i for i, l in enumerate(LIGNES) if l["cle"] == cle_ligne)
        if idx + 1 < len(LIGNES):
            ligne_courante[0] = idx + 1
            print(f"\n>>> DEPLACEZ LA BARRETTE SUR LE PALIER "
                  f"'{LIGNES[idx + 1]['nom'].upper()}', puis [Espace] <<<\n")
        else:
            print("\n>>> TOUS LES PALIERS SONT ENREGISTRES <<<\n")

    def basculer_enregistrement(event=None):
        if enregistrement["actif"]:
            terminer_enregistrement(force=True)
        else:
            demarrer_enregistrement()

    def refaire_ligne(event=None):
        if enregistrement["actif"]:
            print("[REFUS] Enregistrement en cours.")
            return
        l = ligne_active()
        rpm_commun.pop(l["cle"], None)
        for b in cibles:
            aires[l["cle"]].pop(b["cle"], None)
            rpms[l["cle"]].pop(b["cle"], None)
            chemin = fichier_cellule(l["cle"], b["cle"])
            if os.path.exists(chemin):
                try:
                    os.remove(chemin)
                except OSError:
                    pass
        print(f"[RESET] Palier '{l['nom']}' efface.")

    def capturer(event=None):
        horo = time.strftime("%Y%m%d_%H%M%S")
        nom = os.path.join(REP_BASE, f"cartographie_paliers_{horo}.png")
        fig.savefig(nom, dpi=150, facecolor=fig.get_facecolor())
        print(f"[CAPTURE] '{nom}'")

    btn_rec.on_clicked(basculer_enregistrement)
    btn_prec.on_clicked(lambda e: aller_a(ligne_courante[0] - 1))
    btn_suiv.on_clicked(lambda e: aller_a(ligne_courante[0] + 1))
    btn_refaire.on_clicked(refaire_ligne)
    btn_capture.on_clicked(capturer)

    def on_key(event):
        if event.key == " ":
            basculer_enregistrement()
        elif event.key in ("up", "left"):
            aller_a(ligne_courante[0] - 1)
        elif event.key in ("down", "right", "tab"):
            aller_a(ligne_courante[0] + 1)
        elif event.key in ("r", "R"):
            refaire_ligne()
        elif event.key in ("s", "S"):
            capturer()

    def on_close(event):
        global is_running
        print("\n[FERMETURE] Enregistrement des donnees...")
        is_running = False

    fig.canvas.mpl_connect("key_press_event", on_key)
    fig.canvas.mpl_connect("close_event", on_close)

    plt.show(block=False)
    fig.canvas.flush_events()

    print("\n" + "=" * 74)
    print("CARTOGRAPHIE PAR PALIERS DEMARREE")
    print(f"  Colonnes : {'  '.join(b['cle'] for b in cibles)}")
    print(f"  Paliers  : {' -> '.join(l['nom'] for l in LIGNES)}")
    print(f"  Duree d'un palier : {DUREE_ENREGISTREMENT:.0f} s "
          f"({DUREE_MINIMALE:.0f} s minimum si vous validez a la main)")
    print("  [Espace] enregistrer/valider | [Fleches] changer de ligne")
    print("  [R] refaire la ligne | [S] capture | fermer la fenetre = sauvegarde")
    print("=" * 74 + "\n")

    # ---------------- Boucle d'affichage ------------------------------------------
    caches = {}
    compteurs_prec = {}
    t_dernier_gui = 0.0
    t_dernier_analyse = 0.0
    t_dernier_debit = time.time()

    try:
        while plt.fignum_exists(fig.number) and is_running:
            maintenant = time.time()
            if maintenant - t_dernier_gui < 0.05:
                time.sleep(0.005)
                continue
            t_dernier_gui = maintenant

            with verrou:
                actives = list(cles_actives)
                vue = {c: (np.array(temps_buf[c]), np.array(rssi_buf[c], dtype=float))
                       for c in actives}
                infos_vue = {c: dict(infos[c]) for c in actives}
                msg = message_scan
                rec_actif = enregistrement["actif"]
                rec_t0 = enregistrement["t0"]
                rec_ligne = enregistrement["ligne"]

            # --- Fin automatique du palier ---
            if rec_actif and (maintenant - rec_t0) >= DUREE_ENREGISTREMENT:
                terminer_enregistrement(force=False)
                continue

            if not actives:
                texte_statut.set_text(msg)
                fig.canvas.draw_idle()
                fig.canvas.flush_events()
                continue

            if maintenant - t_dernier_debit >= 1.0:
                dt = maintenant - t_dernier_debit
                with verrou:
                    for c in actives:
                        infos[c]["debit"] = \
                            (infos_vue[c]["total"] - compteurs_prec.get(c, 0)) / dt
                        compteurs_prec[c] = infos_vue[c]["total"]
                t_dernier_debit = maintenant

            # --- Apercu respiratoire en direct ---
            if maintenant - t_dernier_analyse >= PERIODE_ANALYSE:
                t_dernier_analyse = maintenant
                for c in actives:
                    t_arr, y_arr = vue[c]
                    t_sig, sig, aire, rpm = analyser_fenetre(t_arr, y_arr)
                    if sig is not None:
                        caches[c] = (t_sig, sig)
                    with verrou:
                        infos[c]["aire_live"] = aire
                        infos[c]["rpm_live"] = rpm
                    infos_vue[c]["aire_live"] = aire
                    infos_vue[c]["rpm_live"] = rpm

                commun = rythme_commun([caches[c][1] for c in actives if c in caches])
                ax_resp.set_title(
                    TITRE_RESP + "  |  rythme commun : "
                    + (f"{commun:.1f} resp/min" if commun else "signal insuffisant"),
                    fontsize=11, fontweight="bold", pad=6)

            # --- Courbes ---
            t_max_global, y_tous = 0.0, []
            for c in actives:
                t_arr, y_arr = vue[c]
                if len(t_arr) > 1:
                    m = t_arr >= (t_arr[-1] - FENETRE_AFFICHAGE)
                    lignes_rssi[c].set_data(t_arr[m], y_arr[m])
                    t_max_global = max(t_max_global, t_arr[-1])
                    y_tous.extend(y_arr[m])
            for c in actives:
                if c in caches:
                    lignes_resp[c].set_data(*caches[c])

            t_min_vue = max(0.0, t_max_global - FENETRE_AFFICHAGE)
            ax_rssi.set_xlim(t_min_vue,
                             max(t_min_vue + FENETRE_AFFICHAGE, t_max_global + 0.2))
            if y_tous:
                lo, hi = min(y_tous), max(y_tous)
                marge = max(hi - lo, 4.0)
                ax_rssi.set_ylim(lo - 0.15 * marge, hi + 0.55 * marge)
            if caches:
                amp = max(float(np.abs(s).max()) for _, s in caches.values())
                ax_resp.set_ylim(-1.3 * max(amp, 1.0), 2.5 * max(amp, 1.0))

            # --- Barres d'apercu et legendes vivantes ---
            aires_live = {c: infos_vue[c].get("aire_live", 0.0) for c in actives}
            maxi_live = max(aires_live.values(), default=0.0)
            for i, b in enumerate(cibles):
                c = b["cle"]
                a = aires_live.get(c, 0.0) if c in actives else 0.0
                barres[i].set_height(a)
                etiq_barres[i].set_position((i, a))
                etiq_barres[i].set_text(f"{a:.2f}" if a > 0 else "--")

                if c in actives:
                    _, y_arr = vue[c]
                    dbm = f"{y_arr[-1]:>5.0f} dBm" if len(y_arr) else "  --- dBm"
                    rpm = infos_vue[c].get("rpm_live")
                    r_txt = f"{rpm:4.1f} resp/min" if rpm else "  --  resp/min"
                    leg1.get_texts()[i].set_text(
                        f"{c:<6}{dbm}  {infos_vue[c]['debit']:4.1f} Hz")
                    leg2.get_texts()[i].set_text(f"{c:<6}{r_txt}")
                else:
                    leg1.get_texts()[i].set_text(f"{c:<6}  absente")
                    leg2.get_texts()[i].set_text(f"{c:<6}  absente")
            if maxi_live > 0:
                ax_bar.set_ylim(0, maxi_live * 1.35)

            # --- Normalisation sur TOUTE la grille ---
            toutes = [v for d in aires.values() for v in d.values()]
            if rec_actif:
                toutes += [v for v in aires_live.values() if v > 0]
            maxi_grille = max(toutes) if toutes else 1.0
            maxi_grille = maxi_grille if maxi_grille > 1e-9 else 1.0

            # --- Cellules ---
            for il, l in enumerate(LIGNES):
                est_active = (il == ligne_courante[0])
                en_cours = rec_actif and (l["cle"] == rec_ligne)
                for b in cibles:
                    c = b["cle"]
                    cle = (l["cle"], c)
                    aire = aires[l["cle"]].get(c)

                    # Pendant l'enregistrement, la ligne affiche l'apercu en direct
                    if en_cours and c in actives and aires_live.get(c, 0) > 0:
                        valeur, provisoire = aires_live[c], True
                    else:
                        valeur, provisoire = aire, False

                    if valeur:
                        vn = float(np.clip(valeur / maxi_grille, 0.0, 1.0))
                        cellules[cle].set_facecolor(cmap(norm(vn)))
                        # Cellule douteuse : aire mesuree, mais aucun rythme fiable
                        douteuse = (not provisoire
                                    and not rpms[l["cle"]].get(c))
                        textes_cellules[cle].set_text(
                            f"({vn:.2f})" if provisoire
                            else f"{vn:.2f}?" if douteuse else f"{vn:.2f}")
                        textes_cellules[cle].set_color(
                            "#ffd166" if provisoire
                            else "#8a93a3" if douteuse else "#ffffff")
                    else:
                        cellules[cle].set_facecolor("#1a1d26")
                        textes_cellules[cle].set_text("--")
                        textes_cellules[cle].set_color("#5b6475")

                    cadres[cle].set_edgecolor("#55607a" if est_active else "#2b323f")

            # Cadre de la ligne active (clignote pendant l'enregistrement)
            y0_actif = y_haut - (ligne_courante[0] + 1) * hauteur_ligne
            cadre_actif.set_y(y0_actif)
            if rec_actif:
                cadre_actif.set_edgecolor(
                    "#ff4d4d" if int(maintenant * 3) % 2 == 0 else "#8c2f2f")
            else:
                cadre_actif.set_edgecolor("#ffd166")

            # --- Barre de progression ---
            if rec_actif:
                ecoule = maintenant - rec_t0
                frac = min(1.0, ecoule / DUREE_ENREGISTREMENT)
                barre_prog.set_width((x_droite - x_gauche) * frac)
                txt_prog.set_text(f"{ecoule:4.1f} s / {DUREE_ENREGISTREMENT:.0f} s"
                                  f"   ({frac * 100:3.0f} %)")
            else:
                barre_prog.set_width(0.0)
                faites = sum(1 for l in LIGNES
                             if len(aires[l["cle"]]) >= max(1, len(actives)))
                txt_prog.set_text(f"{faites}/{len(LIGNES)} paliers enregistres")

            # --- Bandeaux ---
            nom_l = ligne_active()["nom"]
            if rec_actif:
                texte_statut.set_color("#ff6b6b")
                texte_statut.set_text(
                    f"ENREGISTREMENT EN COURS   -   palier {nom_l}   -   "
                    f"ne bougez pas la barrette")
            else:
                deja = len(aires[ligne_active()["cle"]])
                texte_statut.set_color("#ffd166")
                texte_statut.set_text(
                    f"Palier actif : {nom_l}   ({deja}/{len(cibles)} voies "
                    f"deja enregistrees)   -   [Espace] pour lancer")

            debit_cumule = sum(infos_vue[c]["debit"] for c in actives)
            avec_canal = [c for c in actives if infos_vue[c].get("canal")]
            if avec_canal:
                perdus = sum(infos_vue[c]["perdus"] for c in avec_canal)
                recus = sum(infos_vue[c]["total"] for c in avec_canal)
                txt_canal = (f" | canal sur {len(avec_canal)}/{len(actives)} voies, "
                             f"pertes {100.0 * perdus / max(1, recus + perdus):.2f} %")
            else:
                txt_canal = " | canal : firmware d'origine"
            texte_bas.set_text(
                f"{len(actives)}/{len(cibles)} voies | debit cumule "
                f"{debit_cumule:5.1f} Hz (cible {FS_REEL * len(actives):.0f})"
                + txt_canal + " | "
                + " ".join(f"{c}:{infos_vue[c]['etat'][:11]}" for c in actives))

            fig.canvas.draw_idle()
            fig.canvas.flush_events()

    except KeyboardInterrupt:
        print("\n[STOP] Arret demande par l'utilisateur.")
    finally:
        is_running = False
        sauver_tout()


# ======================================================================================
# 8. POINT D'ENTREE
# ======================================================================================
if __name__ == "__main__":
    args = list(sys.argv[1:])
    if "--simu" in args:
        mode_simu = True
        args.remove("--simu")
    demandees = [a.upper() for a in args]
    cibles = ([b for b in BALISES if b["cle"].upper() in demandees]
              if demandees else BALISES)
    if not cibles:
        print(f"[ERREUR] Aucune balise connue parmi {demandees}.")
        print(f"         Configurees : {', '.join(b['cle'] for b in BALISES)}")
        sys.exit(1)
    if not BLEAK_DISPONIBLE and not mode_simu:
        print("[NOTE] bleak n'est pas installe : passage en mode simulation.")
    try:
        lancer(cibles)
    except KeyboardInterrupt:
        print("\nProgramme arrete.")
