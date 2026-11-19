"""
========================================================================================
MONITEUR GRAPHIQUE TEMPS REEL - CINQ CAPTEURS RESPIRATOIRES NORDIC
========================================================================================
  1. Recherche les 5 modules (HJ180, HJ2, HJ3, HJ4, HJ5) et demarre avec ceux presents.
  2. Etablit les connexions BLE simultanees, etalees pour menager la pile Windows.
  3. Affiche en temps reel fluide (25 FPS) trois graphiques :
       - Haut   : Signaux Radio Bruts (dBm), une courbe par voie
       - Milieu : Ondes Respiratoires Filtrees (0.15 - 0.45 Hz) + resp/min par voie
       - Bas    : Gradients differentiels par rapport a la voie de reference
  4. Sauvegarde automatique du flux complet dans 'respiration_multi_live.csv'.

Identification des voies : chaque voie a SA couleur ET SON style de trait, car
cinq couleurs seules ne sont pas distinguables de facon fiable (notamment en
vision des couleurs deficiente). Les deux encodages sont rappeles dans la legende.

Commandes clavier : [Espace] pause/reprise | [S] capture PNG | [M] repere
                    (debut/fin d'apnee, changement de posture...) | [Fermeture] sauvegarde
Usage :
    python moniteur_5_balises.py              -> les 5 voies, arret a la main
    python moniteur_5_balises.py HJ3 HJ4      -> uniquement HJ3 et HJ4
    python moniteur_5_balises.py --test t0_vide --duree 300
        -> arret automatique apres 300 s de donnees, fichiers nommes
           2026-11-19_t0_vide_<heure>_hj2.csv, ..._multi.csv, ..._reperes.csv
Les fichiers ne sont jamais ecrases : chaque session a sa date et son heure.
========================================================================================
"""

import asyncio
from collections import deque
import struct
import sys
import threading
import time
from bleak import BleakClient, BleakScanner
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.signal import butter, filtfilt, find_peaks, medfilt, savgol_filter

# --------------------------------------------------------------------------------------
# CONFIGURATION ET CIBLES
# --------------------------------------------------------------------------------------
UUID_CHAR = "00002a37-0000-1000-8000-00805f9b34fb"

# Les 5 voies, dans l'ordre. La couleur et le style suivent la POSITION dans cette
# liste : une voie garde donc son apparence meme si une autre est absente.
BALISES = [
    {"cle": "HJ180", "nom_ble": "HJ180_Respiration", "adresse": "DF:A8:C6:67:83:DF",
     "couleur": "#3987e5", "style": "-",                 "role": "Thorax haut"},
    {"cle": "HJ2",   "nom_ble": "HJ2_Respiration",   "adresse": "F9:5A:51:2D:0D:C8",
     "couleur": "#d95926", "style": "--",                "role": "Thorax bas"},
    {"cle": "HJ3",   "nom_ble": "HJ3_Respiration",   "adresse": None,
     "couleur": "#199e70", "style": "-.",                "role": "Abdomen"},
    {"cle": "HJ4",   "nom_ble": "HJ4_Respiration",   "adresse": "E4:21:61:62:8E:BA",
     "couleur": "#c98500", "style": ":",                 "role": "Dos"},
    {"cle": "HJ5",   "nom_ble": "HJ5_Respiration",   "adresse": None,
     "couleur": "#d55181", "style": (0, (9, 2, 1, 2, 1, 2)), "role": "Reference"},
]

FS_NOMINALE = 40.0          # Hz
FENETRE_SECONDES = 30.0     # 30 s : il faut voir au moins 3 cycles a 6 resp/min

# Bande respiratoire : 0.08 - 0.8 Hz = 5 a 48 resp/min (l'ancienne bande
# 0.15 - 0.45 Hz effacait la respiration lente du test au metronome a 6/min)
BANDE_RESP = (0.08, 0.80)

# Remplis par la ligne de commande (--test, --duree)
NOM_TEST = "session"
DUREE_ENREGISTREMENT = None   # secondes, None = arret a la main
reperes = []                  # (timestamp, numero) poses avec la touche M
TAILLE_BUFFER = int(FENETRE_SECONDES * FS_NOMINALE)   # 600 points par voie

ATTENTE_MAX_SECONDES = 45.0   # au-dela, on demarre avec les balises presentes
MIN_BALISES = 1
MODE_STRICT = False           # True = attendre OBLIGATOIREMENT toutes les balises
DELAI_ENTRE_CONNEXIONS = 1.2
CANAL_REFERENCE = None        # cle de la voie de reference (None = 1re connectee)

# Cadences de calcul : le trace suit 25 FPS, les filtres sont plus lents volontairement
PERIODE_FILTRAGE = 0.15       # s, recalcul des ondes respiratoires
PERIODE_RPM = 1.0             # s, recalcul des frequences respiratoires

# Couleurs de l'interface
C_FOND_GRILLE = "#252836"
C_TEXTE = "#f0efec"
C_TEXTE_DOUX = "#a8b2c1"

# --------------------------------------------------------------------------------------
# ETAT PARTAGE ENTRE LE THREAD BLE ET L'INTERFACE
# --------------------------------------------------------------------------------------
cles_actives = []                  # rempli apres le scan
temps_buf, rssi_buf = {}, {}       # buffers circulaires pour l'affichage
historiques = {}                   # historiques complets pour le CSV
infos = {}                         # nom, adresse, etat, total, debit par voie

verrou = threading.Lock()
is_running = True
is_paused = False
t_debut = time.time()
message_scan = "Recherche active des balises..."


def _init_buffers(cles):
    for c in cles:
        temps_buf[c] = deque(maxlen=TAILLE_BUFFER)
        rssi_buf[c] = deque(maxlen=TAILLE_BUFFER)
        historiques[c] = []


# --------------------------------------------------------------------------------------
# FILTRE RESPIRATOIRE PHYSIOLOGIQUE
# --------------------------------------------------------------------------------------
def filtrer_signal(y_brut, fs=40.0):
    if len(y_brut) < 40:
        return np.zeros_like(y_brut)

    # 1. Elimination des valeurs aberrantes (decrochages a -120 dBm)
    mediane = np.median(y_brut)
    y_clip = np.clip(y_brut, mediane - 15.0, mediane + 15.0)

    # 2. Lissage median puis polynomial Savitzky-Golay
    noyau = 5 if len(y_clip) >= 5 else 1
    y_med = medfilt(y_clip, kernel_size=noyau)
    w_len = 15 if len(y_med) >= 15 else (len(y_med) // 2) * 2 + 1
    if w_len > 2:
        y_lisse = savgol_filter(y_med, window_length=w_len, polyorder=2)
    else:
        y_lisse = y_med

    # 3. Extraction de la bande respiratoire (BANDE_RESP)
    try:
        nyq = 0.5 * fs
        b, a = butter(2, [BANDE_RESP[0] / nyq, BANDE_RESP[1] / nyq], btype="band")
        y_resp = filtfilt(b, a, y_lisse)
    except Exception:
        y_resp = y_lisse - np.mean(y_lisse)

    return y_resp


def calculer_rpm(t, y_resp, fs=40.0):
    """Frequence respiratoire en respirations par minute, ou None."""
    if len(y_resp) < 40:
        return None
    pics, _ = find_peaks(y_resp, distance=int(fs * 1.5))
    if len(pics) < 2:
        return None
    duree = t[pics[-1]] - t[pics[0]]
    if duree <= 0:
        return None
    return ((len(pics) - 1) / duree) * 60.0


# --------------------------------------------------------------------------------------
# DECOUVERTE DES BALISES
# --------------------------------------------------------------------------------------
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


# --------------------------------------------------------------------------------------
# THREAD D'ACQUISITION BLUETOOTH CONCURRENTE
# --------------------------------------------------------------------------------------
def worker_bluetooth(cibles):
    global message_scan, cles_actives

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    async def client_module(cle, dev, index):
        paquets_invalides = [0]

        def notification_cb(sender, data):
            if len(data) != 4:
                paquets_invalides[0] += 1
                return
            rssi = struct.unpack("<i", data)[0]
            t_abs = time.time()
            t_rel = t_abs - t_debut
            with verrou:
                temps_buf[cle].append(t_rel)
                rssi_buf[cle].append(rssi)
                historiques[cle].append((t_abs, t_rel, rssi))
                infos[cle]["total"] += 1

        await asyncio.sleep(index * DELAI_ENTRE_CONNEXIONS)

        while is_running:
            try:
                with verrou:
                    infos[cle]["etat"] = "Connexion..."
                print(f"[BLE] Connexion a {cle} [{dev.address}]...")

                async with BleakClient(dev, timeout=15.0) as client:
                    with verrou:
                        infos[cle]["etat"] = "Connectee"
                    print(f"[OK] {cle} connectee, streaming {FS_NOMINALE:.0f} Hz actif.")
                    await client.start_notify(UUID_CHAR, notification_cb)

                    while is_running and client.is_connected:
                        await asyncio.sleep(0.08)

                    try:
                        await client.stop_notify(UUID_CHAR)
                    except Exception:
                        pass

                if not is_running:
                    with verrou:
                        infos[cle]["etat"] = "Terminee"
                    if paquets_invalides[0]:
                        print(f"[NOTE] {cle} : {paquets_invalides[0]} paquet(s) "
                              f"de taille inattendue ignore(s).")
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
        global message_scan, cles_actives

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
                    print(f"  --> [TROUVEE] {cle} : {nom or '(sans nom)'} "
                          f"[{dev.address}] {adv.rssi} dBm")

            manquantes = [b["cle"] for b in cibles if b["cle"] not in trouvees]
            with verrou:
                message_scan = (f"Scan : {len(trouvees)}/{len(cibles)} balises. "
                                f"En attente : {', '.join(manquantes) or 'aucune'}")

            if not manquantes:
                break
            ecoule = time.time() - t0
            if not MODE_STRICT and ecoule >= ATTENTE_MAX_SECONDES:
                if len(trouvees) >= MIN_BALISES:
                    print(f"[INFO] Delai atteint, demarrage avec {len(trouvees)} "
                          f"balise(s). Absentes : {', '.join(manquantes)}")
                    break
                print("[ERREUR] Delai atteint, aucune balise detectee.")
                return
            print(f"[SCAN] En attente ({ecoule:.0f}s) : {', '.join(manquantes)}")
            await asyncio.sleep(1.5)

        if not is_running or not trouvees:
            return

        ordre = [b["cle"] for b in cibles if b["cle"] in trouvees]
        with verrou:
            cles_actives.extend(ordre)
            _init_buffers(ordre)
            for c in ordre:
                dev, nom = trouvees[c]
                infos[c] = {"nom": nom, "adresse": dev.address, "etat": "En attente",
                            "total": 0, "debit": 0.0, "rpm": None}
            message_scan = f"Connexion simultanee a {len(ordre)} balise(s)..."

        print("\n" + "=" * 70)
        print(f"{len(ordre)} BALISE(S) DETECTEE(S) - CONNEXION SIMULTANEE EN COURS")
        for c in ordre:
            print(f"  * {c:<6} {infos[c]['nom']:<22} [{infos[c]['adresse']}]")
        print("=" * 70 + "\n")

        await asyncio.gather(*[
            client_module(c, trouvees[c][0], i) for i, c in enumerate(ordre)
        ])

    try:
        loop.run_until_complete(scan_et_connexion())
    finally:
        loop.close()


# --------------------------------------------------------------------------------------
# INTERFACE GRAPHIQUE TEMPS REEL
# --------------------------------------------------------------------------------------
def lancer_moniteur(cibles):
    global is_running, is_paused

    t_ble = threading.Thread(target=worker_bluetooth, args=(cibles,), daemon=True)
    t_ble.start()

    plt.style.use("dark_background")
    plt.ion()
    fig, (ax_brut, ax_resp, ax_delta) = plt.subplots(
        3, 1, figsize=(14, 9.5), sharex=True)
    fig.canvas.manager.set_window_title(
        f"Moniteur Respiratoire {len(cibles)} Voies - Nordic nRF52811")

    conf = {b["cle"]: b for b in cibles}

    # Les legendes sont creees avec des etiquettes de largeur MAXIMALE : matplotlib
    # fige la taille du cadre a la creation et ne la recalcule pas quand on met le
    # texte a jour. Sans ce gabarit, les dernieres voies deviennent illisibles.
    GABARIT_1 = "HJ180 Thorax haut: -100 dBm (00.0 Hz)"
    GABARIT_2 = "HJ180: 00.0 resp/min      "
    GABARIT_3 = "HJ180 - HJ180 (reference) "
    police_legende = {"family": "monospace", "size": 9}

    # Une ligne par voie dans chaque panneau, creees d'avance
    lignes_brut, lignes_resp, lignes_delta = {}, {}, {}
    for b in cibles:
        c = b["cle"]
        (lignes_brut[c],) = ax_brut.plot(
            [], [], color=b["couleur"], ls=b["style"], lw=1.8, label=GABARIT_1)
        (lignes_resp[c],) = ax_resp.plot(
            [], [], color=b["couleur"], ls=b["style"], lw=2.2, label=GABARIT_2)
        (lignes_delta[c],) = ax_delta.plot(
            [], [], color=b["couleur"], ls=b["style"], lw=1.8, label=GABARIT_3)

    ax_brut.set_ylabel("RSSI (dBm)", fontsize=11, fontweight="bold")
    ax_brut.set_title("1. SIGNAUX RADIO BRUTS EN DIRECT (dBm)",
                      fontsize=12, fontweight="bold", pad=8)
    ax_brut.grid(True, color=C_FOND_GRILLE, linestyle="--", alpha=0.7)
    leg1 = ax_brut.legend(loc="upper left", framealpha=0.75, ncol=2,
                          prop=police_legende, labelspacing=0.3, borderpad=0.5)

    ax_resp.set_ylabel("Amplitude (dB)", fontsize=11, fontweight="bold")
    ax_resp.set_title(f"2. ONDES RESPIRATOIRES FILTREES "
                      f"({BANDE_RESP[0]:.2f} - {BANDE_RESP[1]:.2f} Hz)",
                      fontsize=12, fontweight="bold", pad=8)
    ax_resp.set_ylim(-3.5, 5.0)
    ax_resp.grid(True, color=C_FOND_GRILLE, linestyle="--", alpha=0.7)
    leg2 = ax_resp.legend(loc="upper left", framealpha=0.75, ncol=2,
                          prop=police_legende, labelspacing=0.3, borderpad=0.5)

    ax_delta.axhline(0, color="#ffffff", lw=0.8, ls="--", alpha=0.35)
    ax_delta.set_ylabel("Ecart (dB)", fontsize=11, fontweight="bold")
    ax_delta.set_xlabel("Temps ecoule (secondes)", fontsize=11, fontweight="bold")
    ax_delta.set_title("3. GRADIENTS DIFFERENTIELS PAR RAPPORT A LA VOIE DE REFERENCE",
                       fontsize=12, fontweight="bold", pad=8)
    ax_delta.grid(True, color=C_FOND_GRILLE, linestyle="--", alpha=0.7)
    leg3 = ax_delta.legend(loc="upper left", framealpha=0.75, ncol=2,
                           prop=police_legende, labelspacing=0.3, borderpad=0.5)

    info_text = fig.text(0.012, 0.015, "Recherche des modules Bluetooth...",
                         fontsize=9, fontfamily="monospace", color=C_TEXTE_DOUX)

    def on_key(event):
        global is_paused
        if event.key == " ":
            is_paused = not is_paused
            print(f"[CLAVIER] Mode {'PAUSE (fige)' if is_paused else 'LECTURE EN DIRECT'}")
        elif event.key in ("m", "M"):
            reperes.append((time.time(), len(reperes) + 1))
            print(f"[REPERE] n{len(reperes)} pose a "
                  f"{time.time() - t_debut:.1f} s")
        elif event.key in ("s", "S"):
            horo = time.strftime("%Y%m%d_%H%M%S")
            fichier = f"capture_respiration_{horo}.png"
            fig.savefig(fichier, dpi=150, facecolor=fig.get_facecolor())
            print(f"[CAPTURE] Image sauvegardee : '{fichier}'")

    def on_close(event):
        global is_running
        print("\n[FERMETURE] Enregistrement des donnees...")
        is_running = False

    fig.canvas.mpl_connect("key_press_event", on_key)
    fig.canvas.mpl_connect("close_event", on_close)

    # Marges fixees a la main : tight_layout entre en conflit avec la mise a jour
    # continue des legendes et finit par rogner le panneau du bas.
    fig.subplots_adjust(left=0.065, right=0.985, top=0.955, bottom=0.088, hspace=0.33)
    plt.show(block=False)
    fig.canvas.flush_events()

    print("\n" + "=" * 70)
    print("MONITEUR TEMPS REEL DEMARRE")
    print(f"  * {len(cibles)} voie(s) demandee(s) : "
          f"{', '.join(b['cle'] for b in cibles)}")
    print("  * [Espace] : figer / reprendre l'affichage")
    print("  * [S]      : sauvegarder une capture PNG")
    print("  * Fermer la fenetre : sauvegarde automatique des CSV")
    print("=" * 70 + "\n")

    compteurs_prec = {}
    t_dernier_debit = time.time()
    t_dernier_gui = 0.0
    t_dernier_filtre = 0.0
    t_dernier_rpm = 0.0
    caches_resp = {}   # cle -> (t, y_resp) conserves entre deux filtrages
    t_premier_echantillon = None   # le chrono de --duree part de la 1re mesure

    try:
        while plt.fignum_exists(fig.number) and is_running:
            t_maintenant = time.time()

            if DUREE_ENREGISTREMENT:
                if t_premier_echantillon is None:
                    with verrou:
                        if any(historiques.get(c) for c in cles_actives):
                            t_premier_echantillon = t_maintenant
                            print(f"[CHRONO] Enregistrement de "
                                  f"{DUREE_ENREGISTREMENT:.0f} s demarre.")
                elif t_maintenant - t_premier_echantillon >= DUREE_ENREGISTREMENT:
                    print(f"\n[CHRONO] {DUREE_ENREGISTREMENT:.0f} s atteintes, "
                          f"arret automatique.")
                    break

            if t_maintenant - t_dernier_gui < 0.04:   # 25 FPS
                time.sleep(0.005)
                continue
            t_dernier_gui = t_maintenant

            if is_paused:
                fig.canvas.flush_events()
                continue

            with verrou:
                actives = list(cles_actives)
                donnees_vue = {c: (np.array(temps_buf[c]),
                                   np.array(rssi_buf[c], dtype=float))
                               for c in actives}
                infos_vue = {c: dict(infos[c]) for c in actives}
                msg = message_scan

            if not actives:
                info_text.set_text(f"STATUT : {msg}")
                fig.canvas.draw_idle()
                fig.canvas.flush_events()
                continue

            # Debits reels, une fois par seconde
            if t_maintenant - t_dernier_debit >= 1.0:
                dt = t_maintenant - t_dernier_debit
                with verrou:
                    for c in actives:
                        prec = compteurs_prec.get(c, 0)
                        infos[c]["debit"] = (infos_vue[c]["total"] - prec) / dt
                        compteurs_prec[c] = infos_vue[c]["total"]
                t_dernier_debit = t_maintenant

            # Voie de reference : celle configuree, sinon la premiere connectee
            ref = CANAL_REFERENCE if CANAL_REFERENCE in actives else actives[0]

            # Filtrage respiratoire, a cadence reduite (5 voies a 25 FPS = trop lourd)
            filtrer_maintenant = (t_maintenant - t_dernier_filtre) >= PERIODE_FILTRAGE
            if filtrer_maintenant:
                t_dernier_filtre = t_maintenant
                for c in actives:
                    t, y = donnees_vue[c]
                    if len(t) > 20:
                        caches_resp[c] = (t, filtrer_signal(y, fs=FS_NOMINALE))

            # Frequences respiratoires, une fois par seconde
            if t_maintenant - t_dernier_rpm >= PERIODE_RPM:
                t_dernier_rpm = t_maintenant
                with verrou:
                    for c in actives:
                        if c in caches_resp:
                            t_c, y_c = caches_resp[c]
                            infos[c]["rpm"] = calculer_rpm(t_c, y_c, fs=FS_NOMINALE)

            # 1. Courbes brutes
            t_max_global, y_tous = 0.0, []
            for c in actives:
                t, y = donnees_vue[c]
                if len(t) > 1:
                    lignes_brut[c].set_data(t, y)
                    t_max_global = max(t_max_global, t[-1])
                    y_tous.extend(y)

            # 2. Ondes respiratoires
            for c in actives:
                if c in caches_resp:
                    t_c, y_c = caches_resp[c]
                    lignes_resp[c].set_data(t_c, y_c)

            # 3. Gradients par rapport a la reference
            t_ref, y_ref = donnees_vue[ref]
            deltas_tous = []
            for c in actives:
                if c == ref:
                    lignes_delta[c].set_data([], [])
                    continue
                t_c, y_c = donnees_vue[c]
                if len(t_c) > 20 and len(t_ref) > 20:
                    tc_min = max(t_c[0], t_ref[0])
                    tc_max = min(t_c[-1], t_ref[-1])
                    if tc_max > tc_min:
                        grille = np.linspace(tc_min, tc_max,
                                             min(len(t_c), len(t_ref)))
                        d_val = (np.interp(grille, t_c, y_c)
                                 - np.interp(grille, t_ref, y_ref))
                        lignes_delta[c].set_data(grille, d_val)
                        deltas_tous.extend(d_val)

            # Echelles. La marge haute est plus large que la basse : elle reserve
            # la place de la legende, qui sinon recouvre les courbes.
            t_min_vue = max(0.0, t_max_global - FENETRE_SECONDES)
            ax_brut.set_xlim(t_min_vue,
                             max(t_min_vue + FENETRE_SECONDES, t_max_global + 0.2))
            if y_tous:
                lo, hi = min(y_tous), max(y_tous)
                marge = max(hi - lo, 4.0)
                ax_brut.set_ylim(lo - 0.15 * marge, hi + 0.55 * marge)
            if deltas_tous:
                lo, hi = min(deltas_tous), max(deltas_tous)
                marge = max(hi - lo, 3.0)
                ax_delta.set_ylim(lo - 0.15 * marge, hi + 0.55 * marge)
            if any(c in caches_resp for c in actives):
                amp = max((np.abs(caches_resp[c][1]).max()
                           for c in actives if c in caches_resp), default=3.0)
                amp = max(float(amp), 1.0)
                ax_resp.set_ylim(-1.3 * amp, 2.5 * amp)

            # Legendes vivantes
            for i, b in enumerate(cibles):
                c = b["cle"]
                if c in actives:
                    t, y = donnees_vue[c]
                    val = f"{y[-1]:.0f} dBm" if len(y) else infos_vue[c]["etat"]
                    leg1.get_texts()[i].set_text(
                        f"{c} {b['role']}: {val} ({infos_vue[c]['debit']:.1f} Hz)")
                    rpm = infos_vue[c]["rpm"]
                    leg2.get_texts()[i].set_text(
                        f"{c}: {f'{rpm:.1f} resp/min' if rpm else '--'}")
                    leg3.get_texts()[i].set_text(
                        f"{c} - {ref}" if c != ref else f"{c} (reference)")
                else:
                    leg1.get_texts()[i].set_text(f"{c}: absente")
                    leg2.get_texts()[i].set_text(f"{c}: --")
                    leg3.get_texts()[i].set_text(f"{c}: --")

            total_echant = sum(infos_vue[c]["total"] for c in actives)
            debit_cumule = sum(infos_vue[c]["debit"] for c in actives)
            etats_txt = " | ".join(
                f"{c}:{infos_vue[c]['total']}" for c in actives)
            chrono = ""
            if DUREE_ENREGISTREMENT and t_premier_echantillon:
                reste = DUREE_ENREGISTREMENT - (t_maintenant - t_premier_echantillon)
                chrono = f"reste {max(reste, 0):.0f} s | "
            info_text.set_text(
                f"{NOM_TEST} | {chrono}reperes {len(reperes)} [M] | "
                f"{len(actives)} voie(s) | reference {ref} | "
                f"{total_echant} ech. | debit cumule {debit_cumule:.0f} Hz "
                f"(cible {FS_NOMINALE * len(actives):.0f}) | {etats_txt} | "
                f"[Espace] pause  [S] capture"
            )

            fig.canvas.draw_idle()
            fig.canvas.flush_events()

    except KeyboardInterrupt:
        print("\n[STOP] Arret demande par l'utilisateur.")
    finally:
        is_running = False
        sauvegarder_csv_final()


# --------------------------------------------------------------------------------------
# SAUVEGARDE DE L'ENREGISTREMENT COMPLET
# --------------------------------------------------------------------------------------
def sauvegarder_csv_final():
    avec_donnees = [c for c in cles_actives if historiques.get(c)]
    if not avec_donnees:
        print("[NOTE] Aucun echantillon enregistre, aucun fichier ecrit.")
        return

    print("\n" + "=" * 70)
    print("SAUVEGARDE DES DONNEES DE LA SESSION")
    print("=" * 70)

    # Prefixe unique par session : rien n'est jamais ecrase
    prefixe = f"{time.strftime('%Y-%m-%d')}_{NOM_TEST}_{time.strftime('%Hh%M')}"

    # Fichiers bruts individuels (ce sont eux qui servent a l'analyse)
    for c in avec_donnees:
        df = pd.DataFrame(historiques[c], columns=["Timestamp", "Temps_s", "RSSI"])
        fichier = f"{prefixe}_{c.lower()}.csv"
        df.to_csv(fichier, index=False)
        print(f"  -> Brut {c:<6} : '{fichier}' ({len(df)} echantillons)")

    # Reperes poses avec la touche M
    if reperes:
        df_r = pd.DataFrame([(t, t - t_debut, n) for t, n in reperes],
                            columns=["Timestamp", "Temps_s", "Repere"])
        df_r.to_csv(f"{prefixe}_reperes.csv", index=False)
        print(f"  -> Reperes     : '{prefixe}_reperes.csv' ({len(df_r)} reperes)")

    if len(avec_donnees) < 2:
        print("=" * 70)
        return

    # Fichier synchronise multi-voies
    t_min = max(historiques[c][0][0] for c in avec_donnees)
    t_max = min(historiques[c][-1][0] for c in avec_donnees)

    if t_max <= t_min:
        print("  [ATTENTION] Pas de fenetre temporelle commune a toutes les voies.")
        print("              Les fichiers bruts individuels restent exploitables.")
        print("=" * 70)
        return

    grille = np.arange(t_min, t_max, 1.0 / FS_NOMINALE)
    ref = CANAL_REFERENCE if CANAL_REFERENCE in avec_donnees else avec_donnees[0]

    sync, colonnes = {}, {
        "Timestamp": grille,
        "Temps_s": np.round(grille - grille[0], 4),
    }
    for c in avec_donnees:
        t = [x[0] for x in historiques[c]]
        r = [x[2] for x in historiques[c]]
        sync[c] = np.interp(grille, t, r)
        colonnes[f"RSSI_{c}"] = np.round(sync[c], 2)
    for c in avec_donnees:
        if c != ref:
            colonnes[f"Delta_{c}_{ref}"] = np.round(sync[c] - sync[ref], 2)

    matrice = np.vstack([sync[c] for c in avec_donnees])
    colonnes["Dispersion_dB"] = np.round(matrice.max(axis=0) - matrice.min(axis=0), 2)

    df = pd.DataFrame(colonnes)
    df.to_csv(f"{prefixe}_multi.csv", index=False)

    print(f"  -> Synchronise : '{prefixe}_multi.csv' ({len(df)} points, "
          f"reference {ref})")
    print("-" * 70)
    for c in avec_donnees:
        serie = df[f"RSSI_{c}"]
        print(f"  {c:<7} moyenne {serie.mean():7.1f} dBm | "
              f"min {serie.min():6.1f} | max {serie.max():6.1f}")
    print(f"  Dispersion entre voies : moyenne {df['Dispersion_dB'].mean():.2f} dB | "
          f"max {df['Dispersion_dB'].max():.2f} dB")
    print("=" * 70)


if __name__ == "__main__":
    import argparse
    parseur = argparse.ArgumentParser(description="Moniteur respiratoire 5 balises")
    parseur.add_argument("balises", nargs="*", help="ex. HJ2 HJ3 (defaut : toutes)")
    parseur.add_argument("--test", default="session",
                         help="nom du test dans les fichiers, ex. t0_vide, t2_15rpm_r1")
    parseur.add_argument("--duree", type=float, default=None,
                         help="arret automatique apres N secondes de donnees")
    args = parseur.parse_args()
    NOM_TEST = args.test.replace(" ", "_")
    DUREE_ENREGISTREMENT = args.duree

    demandees = [a.upper() for a in args.balises]
    cibles = ([b for b in BALISES if b["cle"].upper() in demandees]
              if demandees else BALISES)
    if not cibles:
        print(f"[ERREUR] Aucune balise connue parmi {demandees}.")
        print(f"         Balises configurees : {', '.join(b['cle'] for b in BALISES)}")
        sys.exit(1)
    try:
        lancer_moniteur(cibles)
    except KeyboardInterrupt:
        print("\nProgramme arrete.")