"""
========================================================================================
MONITEUR GRAPHIQUE TEMPS REEL - DOUBLE CAPTEUR RESPIRATOIRE NORDIC (HJ1 & HJ2)
========================================================================================
Exigence absolue :
  1. Recherche et attend la detection OBLIGATOIRE des DEUX modules (HJ1 et HJ2).
  2. Etablit la connexion simultanee aux deux balises en parallele (asyncio.gather).
  3. Affiche en temps reel fluide (25 FPS) les 3 signaux :
       - Haut   : Signaux Radio Bruts (dBm) - HJ1 (Cyan) & HJ2 (Orange)
       - Milieu : Ondes Respiratoires Filtrees (0.15 - 0.45 Hz)
       - Bas    : Gradient / Difference Respiratoire (Δ = HJ1 - HJ2)
  4. Sauvegarde automatique du flux complet dans 'respiration_double_live.csv'.
========================================================================================
"""

import asyncio
from collections import deque
import os
import signal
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

# Profils d'identification des deux modules
CIBLES_HJ1 = {
    "noms": ["hj180_respiration", "hj1_respiration", "hj180", "hj1"],
    "adresses": ["DF:A8:C6:67:83:DF"],
}

CIBLES_HJ2 = {
    "noms": ["hj2_respiration", "hj2", "hj3_respiration", "hj3"],
    "adresses": ["F9:5A:51:2D:0D:C8"],
}

FS_NOMINALE = 40.0  # Hz
FENETRE_SECONDES = 15.0
TAILLE_BUFFER = int(FENETRE_SECONDES * FS_NOMINALE)  # 600 points

# Buffers circulaires pour affichage en direct
temps_hj1 = deque(maxlen=TAILLE_BUFFER)
rssi_hj1 = deque(maxlen=TAILLE_BUFFER)

temps_hj2 = deque(maxlen=TAILLE_BUFFER)
rssi_hj2 = deque(maxlen=TAILLE_BUFFER)

# Historiques complets pour archivage CSV
hist_hj1 = []
hist_hj2 = []

verrou = threading.Lock()
is_running = True
is_paused = False
t_debut = time.time()

etat = {
    "hj1_detecte": False,
    "hj2_detecte": False,
    "nom1": "HJ1 (En attente...)",
    "nom2": "HJ2 (En attente...)",
    "status1": "Recherche...",
    "status2": "Recherche...",
    "debit1": 0.0,
    "debit2": 0.0,
    "total1": 0,
    "total2": 0,
    "rpm1": 0.0,
    "rpm2": 0.0,
    "message_scan": "Recherche active des deux balises...",
}


# --------------------------------------------------------------------------------------
# FILTRE RESPIRATOIRE PHYSIOLOGIQUE
# --------------------------------------------------------------------------------------
def filtrer_signal(y_brut, fs=40.0):
    if len(y_brut) < 40:
        return np.zeros_like(y_brut)

    # 1. Elimination des valeurs aberrantes (-120 dBm)
    y_clip = np.clip(y_brut, np.median(y_brut) - 15.0, np.median(y_brut) + 15.0)

    # 2. Lissage polynomial Savitzky-Golay
    y_med = medfilt(y_clip, kernel_size=5)
    w_len = 15 if len(y_med) >= 15 else (len(y_med) // 2) * 2 + 1
    y_lisse = savgol_filter(y_med, window_length=w_len, polyorder=2)

    # 3. Extraction bande respiratoire 0.15 - 0.45 Hz (9 a 27 resp/min)
    try:
        nyq = 0.5 * fs
        b, a = butter(2, [0.15 / nyq, 0.45 / nyq], btype="band")
        y_resp = filtfilt(b, a, y_lisse)
    except Exception:
        y_resp = y_lisse - np.mean(y_lisse)

    return y_resp


# --------------------------------------------------------------------------------------
# THREAD D'ACQUISITION BLUETOOTH CONCURRENTE
# --------------------------------------------------------------------------------------
def worker_bluetooth():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    async def client_module(dev, est_module_1, nom_balise):
        cle_statut = "status1" if est_module_1 else "status2"

        def notification_cb(sender, data):
            rssi = struct.unpack("<i", data)[0]
            t = time.time() - t_debut
            with verrou:
                if est_module_1:
                    temps_hj1.append(t)
                    rssi_hj1.append(rssi)
                    hist_hj1.append((time.time(), t, rssi))
                    etat["total1"] += 1
                else:
                    temps_hj2.append(t)
                    rssi_hj2.append(rssi)
                    hist_hj2.append((time.time(), t, rssi))
                    etat["total2"] += 1

        while is_running:
            try:
                with verrou:
                    etat[cle_statut] = "Connexion..."
                print(f"[BLE] Connexion en cours a {nom_balise} [{dev.address}]...")

                async with BleakClient(dev, timeout=14.0) as client:
                    with verrou:
                        etat[cle_statut] = "Connecté"
                    print(f"[OK] {nom_balise} CONNECTÉ ! Démarrage du streaming 40 Hz...")
                    await client.start_notify(UUID_CHAR, notification_cb)

                    while is_running and client.is_connected:
                        await asyncio.sleep(0.08)

                    await client.stop_notify(UUID_CHAR)
            except Exception as e:
                with verrou:
                    etat[cle_statut] = f"Déconnecté"
                if is_running:
                    print(f"[ATTENTION] {nom_balise} deconnecte ({e}). Nouvelle tentative dans 2s...")
                    await asyncio.sleep(2.0)

    async def scan_et_connexion_double():
        dev1, dev2 = None, None
        nom1, nom2 = "HJ1", "HJ2"

        # Boucle d'attente STRICTE : continue jusqu'a ce que LES DEUX modules soient detectes
        while is_running and (dev1 is None or dev2 is None):
            with verrou:
                etat["message_scan"] = (
                    f"Recherche... HJ 1 : {'PRÊT' if dev1 else 'ATTENTE ALLUMAGE'} | "
                    f"HJ 2 : {'PRÊT' if dev2 else 'ATTENTE ALLUMAGE'}"
                )
            print(f"[SCAN] En attente des deux modules... (HJ1: {'OK' if dev1 else '---'} | HJ2: {'OK' if dev2 else '---'})")

            try:
                devices = await BleakScanner.discover(timeout=3.5, return_adv=True)
            except Exception as e:
                print(f"[SCAN] Erreur temporaire : {e}")
                await asyncio.sleep(1.0)
                continue

            for d, adv in devices.values():
                nom = (adv.local_name or d.name or "").lower()
                addr = d.address.upper()

                # Reconnaissance Module 1 (HJ 1 / HJ 180)
                if dev1 is None:
                    if addr in CIBLES_HJ1["adresses"] or any(k in nom for k in CIBLES_HJ1["noms"]):
                        dev1 = d
                        nom1 = adv.local_name or d.name or "HJ1_Respiration"
                        print(f"  --> [TROUVE] Module 1 identifie : {nom1} [{d.address}]")
                        with verrou:
                            etat["nom1"] = nom1
                            etat["hj1_detecte"] = True

                # Reconnaissance Module 2 (HJ 2)
                if dev2 is None:
                    if addr in CIBLES_HJ2["adresses"] or any(k in nom for k in CIBLES_HJ2["noms"]):
                        # S'assurer de ne pas confondre avec le module 1
                        if dev1 is None or d.address != dev1.address:
                            dev2 = d
                            nom2 = adv.local_name or d.name or "HJ2_Respiration"
                            print(f"  --> [TROUVE] Module 2 identifie : {nom2} [{d.address}]")
                            with verrou:
                                etat["nom2"] = nom2
                                etat["hj2_detecte"] = True

                # Cas generique : si deux modules HJ quelconques sont en emission
                if dev1 is None and "hj" in nom and (dev2 is None or d.address != dev2.address):
                    dev1 = d
                    nom1 = adv.local_name or d.name or "HJ_Capteur1"
                    with verrou:
                        etat["nom1"] = nom1
                        etat["hj1_detecte"] = True
                elif dev2 is None and "hj" in nom and (dev1 is not None and d.address != dev1.address):
                    dev2 = d
                    nom2 = adv.local_name or d.name or "HJ_Capteur2"
                    with verrou:
                        etat["nom2"] = nom2
                        etat["hj2_detecte"] = True

            if dev1 is None or dev2 is None:
                await asyncio.sleep(1.5)

        if not is_running:
            return

        print("\n" + "=" * 70)
        print("🎉 LES DEUX BALISES SONT DETECTEES ! CONNEXION SIMULTANEE EN COURS...")
        print(f"  * Voie 1 : {nom1} [{dev1.address}]")
        print(f"  * Voie 2 : {nom2} [{dev2.address}]")
        print("=" * 70 + "\n")

        with verrou:
            etat["message_scan"] = f"Connexion simultanee a {nom1} et {nom2}..."

        # Lancement simultane des 2 connexions BLE
        await asyncio.gather(
            client_module(dev1, est_module_1=True, nom_balise=nom1),
            client_module(dev2, est_module_1=False, nom_balise=nom2),
        )

    loop.run_until_complete(scan_et_connexion_double())


# --------------------------------------------------------------------------------------
# INTERFACE GRAPHIQUE TEMPS REEL
# --------------------------------------------------------------------------------------
def lancer_moniteur():
    global is_running, is_paused

    # Demarrage du thread d'acquisition BLE
    t_ble = threading.Thread(target=worker_bluetooth, daemon=True)
    t_ble.start()

    # Configuration de la fenetre Matplotlib
    plt.style.use("dark_background")
    plt.ion()
    fig, (ax_brut, ax_resp, ax_delta) = plt.subplots(3, 1, figsize=(13, 9), sharex=True)
    fig.canvas.manager.set_window_title("Moniteur Respiratoire Double Voie - HJ1 & HJ2 Simultanés")

    c_hj1 = "#00f5d4"  # Cyan brillant (Thorax)
    c_hj2 = "#ff7b00"  # Orange vif (Abdomen)
    c_delta = "#f72585"  # Rose / Magenta (Gradient)
    c_grille = "#252836"

    # Sous-graphique 1 : Signaux bruts radio
    (l_brut1,) = ax_brut.plot([], [], color=c_hj1, lw=1.8, label="HJ 1 (Thorax)")
    (l_brut2,) = ax_brut.plot([], [], color=c_hj2, lw=1.8, label="HJ 2 (Abdomen)")
    ax_brut.set_ylabel("RSSI (dBm)", fontsize=11, fontweight="bold")
    ax_brut.set_title("1. SIGNAUX RADIO BRUTS EN DIRECT (dBm)", fontsize=12, fontweight="bold", pad=8)
    ax_brut.grid(True, color=c_grille, linestyle="--", alpha=0.7)
    leg1 = ax_brut.legend(loc="upper left", framealpha=0.4, fontsize=10)

    # Sous-graphique 2 : Ondes respiratoires filtrees
    (l_resp1,) = ax_resp.plot([], [], color=c_hj1, lw=2.4, label="Onde Respiratoire HJ 1")
    (l_resp2,) = ax_resp.plot([], [], color=c_hj2, lw=2.4, label="Onde Respiratoire HJ 2")
    ax_resp.set_ylabel("Amplitude (dB)", fontsize=11, fontweight="bold")
    ax_resp.set_title("2. ONDES RESPIRATOIRES PHYSIOLOGIQUES FILTRÉES (0.15 - 0.45 Hz)", fontsize=12, fontweight="bold", pad=8)
    ax_resp.set_ylim(-3.5, 3.5)
    ax_resp.grid(True, color=c_grille, linestyle="--", alpha=0.7)
    leg2 = ax_resp.legend(loc="upper left", framealpha=0.4, fontsize=10)

    # Sous-graphique 3 : Gradient differentiel
    (l_delta,) = ax_delta.plot([], [], color=c_delta, lw=2.0, label="Δ RSSI (HJ 1 - HJ 2)")
    ax_delta.axhline(0, color="#ffffff", lw=0.8, ls="--", alpha=0.4)
    ax_delta.set_ylabel("Ecart (dB)", fontsize=11, fontweight="bold")
    ax_delta.set_xlabel("Temps ecoule (secondes)", fontsize=11, fontweight="bold")
    ax_delta.set_title("3. GRADIENT DIFFÉRENTIEL RESPIRATOIRE (Thorax vs Abdomen)", fontsize=12, fontweight="bold", pad=8)
    ax_delta.grid(True, color=c_grille, linestyle="--", alpha=0.7)
    leg3 = ax_delta.legend(loc="upper left", framealpha=0.4, fontsize=10)

    # Encart d'informations temps reel
    info_text = fig.text(
        0.02,
        0.012,
        "Recherche active des deux modules Bluetooth...",
        fontsize=9.5,
        fontfamily="monospace",
        color="#a8dadc",
    )

    def on_key(event):
        global is_paused
        if event.key == " ":
            is_paused = not is_paused
            print(f"[CLAVIER] Mode {'PAUSE (fige)' if is_paused else 'LECTURE EN DIRECT'}")
        elif event.key in ["s", "S"]:
            horo = time.strftime("%Y%m%d_%H%M%S")
            fichier_img = f"capture_respiration_{horo}.png"
            fig.savefig(fichier_img, dpi=150)
            print(f"[CAPTURE] Image sauvegardee : '{fichier_img}'")

    def on_close(event):
        global is_running
        print("\n[FERMETURE] Fermeture de l'interface et enregistrement des donnees...")
        is_running = False

    fig.canvas.mpl_connect("key_press_event", on_key)
    fig.canvas.mpl_connect("close_event", on_close)

    plt.tight_layout()
    plt.subplots_adjust(bottom=0.065, top=0.94)
    plt.show(block=False)
    fig.canvas.flush_events()

    t_derniere_mesure = time.time()
    c1_prev, c2_prev = 0, 0
    t_dernier_update_gui = time.time()

    print("\n=================================================================")
    print("MONITEUR TEMPS REEL DEMARRE !")
    print("  * Le moniteur attend que LES DEUX modules soient allumes.")
    print("  * [Espace] : Figer / Reprendre l'affichage")
    print("  * [S]      : Sauvegarder une capture PNG")
    print("  * Fermer la fenetre : Sauvegarde automatique des donnees CSV")
    print("=================================================================\n")

    try:
        while plt.fignum_exists(fig.number) and is_running:
            t_maintenant = time.time()

            # Rafraichissement a 25 FPS (40 ms)
            if t_maintenant - t_dernier_update_gui >= 0.04:
                t_dernier_update_gui = t_maintenant

                if not is_paused:
                    with verrou:
                        t1 = np.array(temps_hj1)
                        y1 = np.array(rssi_hj1, dtype=float)
                        t2 = np.array(temps_hj2)
                        y2 = np.array(rssi_hj2, dtype=float)
                        n1 = etat["nom1"]
                        n2 = etat["nom2"]
                        st1 = etat["status1"]
                        st2 = etat["status2"]
                        tot1 = etat["total1"]
                        tot2 = etat["total2"]
                        msg_scan = etat["message_scan"]

                    # Calcul des debits reels en Hz
                    if t_maintenant - t_derniere_mesure >= 1.0:
                        dt = t_maintenant - t_derniere_mesure
                        etat["debit1"] = (tot1 - c1_prev) / dt
                        etat["debit2"] = (tot2 - c2_prev) / dt
                        c1_prev = tot1
                        c2_prev = tot2
                        t_derniere_mesure = t_maintenant

                    t_max = max(t1[-1] if len(t1) > 0 else 0.0, t2[-1] if len(t2) > 0 else 0.0)
                    t_min = max(0.0, t_max - FENETRE_SECONDES)

                    # 1. Mise a jour Voie 1
                    rpm1_str = "--"
                    if len(t1) > 20:
                        l_brut1.set_data(t1, y1)
                        y1_resp = filtrer_signal(y1, fs=FS_NOMINALE)
                        l_resp1.set_data(t1, y1_resp)

                        peaks1, _ = find_peaks(y1_resp, distance=int(FS_NOMINALE * 1.5))
                        if len(peaks1) >= 2:
                            d1 = t1[peaks1[-1]] - t1[peaks1[0]]
                            rpm1 = ((len(peaks1) - 1) / d1) * 60.0 if d1 > 0 else 0
                            rpm1_str = f"{rpm1:.1f} resp/min"

                    # 2. Mise a jour Voie 2
                    rpm2_str = "--"
                    if len(t2) > 20:
                        l_brut2.set_data(t2, y2)
                        y2_resp = filtrer_signal(y2, fs=FS_NOMINALE)
                        l_resp2.set_data(t2, y2_resp)

                        peaks2, _ = find_peaks(y2_resp, distance=int(FS_NOMINALE * 1.5))
                        if len(peaks2) >= 2:
                            d2 = t2[peaks2[-1]] - t2[peaks2[0]]
                            rpm2 = ((len(peaks2) - 1) / d2) * 60.0 if d2 > 0 else 0
                            rpm2_str = f"{rpm2:.1f} resp/min"

                    # 3. Gradient differentiel synchronise
                    if len(t1) > 20 and len(t2) > 20:
                        tc_min = max(t1[0], t2[0])
                        tc_max = min(t1[-1], t2[-1])
                        if tc_max > tc_min:
                            g_t = np.linspace(tc_min, tc_max, min(len(t1), len(t2)))
                            d_val = np.interp(g_t, t1, y1) - np.interp(g_t, t2, y2)
                            l_delta.set_data(g_t, d_val)
                            ax_delta.set_ylim(np.min(d_val) - 2.5, np.max(d_val) + 2.5)

                    # Echelles temporelle et d'amplitude
                    ax_brut.set_xlim(t_min, max(t_min + FENETRE_SECONDES, t_max + 0.2))

                    y_tous = []
                    if len(y1) > 0:
                        y_tous.extend(y1)
                    if len(y2) > 0:
                        y_tous.extend(y2)
                    if y_tous:
                        ax_brut.set_ylim(np.min(y_tous) - 3.0, np.max(y_tous) + 3.0)

                    # Textes des legendes
                    r1_val = f"{y1[-1]:.0f} dBm" if len(y1) > 0 else st1
                    r2_val = f"{y2[-1]:.0f} dBm" if len(y2) > 0 else st2
                    leg1.get_texts()[0].set_text(f"{n1}: {r1_val} ({etat['debit1']:.1f} Hz)")
                    leg1.get_texts()[1].set_text(f"{n2}: {r2_val} ({etat['debit2']:.1f} Hz)")

                    leg2.get_texts()[0].set_text(f"Onde {n1} : {rpm1_str}")
                    leg2.get_texts()[1].set_text(f"Onde {n2} : {rpm2_str}")

                    # Barre d'etat inferieure
                    if tot1 > 0 and tot2 > 0:
                        info_text.set_text(
                            f"STATUT : DOUBLE STREAMING ACTIF | [Espace]: Pause | [S]: Capture image | "
                            f"{n1}: {tot1} éch. ({etat['debit1']:.1f} Hz) | "
                            f"{n2}: {tot2} éch. ({etat['debit2']:.1f} Hz)"
                        )
                    else:
                        info_text.set_text(f"STATUT : {msg_scan}")

                fig.canvas.draw_idle()
                fig.canvas.flush_events()

            time.sleep(0.01)

    except KeyboardInterrupt:
        print("\n[STOP] Arret demande par l'utilisateur.")
    finally:
        is_running = False
        sauvegarder_csv_final()


# --------------------------------------------------------------------------------------
# SAUVEGARDE ENREGISTREMENT COMPLET CSV
# --------------------------------------------------------------------------------------
def sauvegarder_csv_final():
    if not hist_hj1 and not hist_hj2:
        return

    print("\nSauvegarde des donnees de la session...")
    if hist_hj1 and hist_hj2:
        t1 = [x[0] for x in hist_hj1]
        r1 = [x[2] for x in hist_hj1]
        t2 = [x[0] for x in hist_hj2]
        r2 = [x[2] for x in hist_hj2]

        t_min = max(t1[0], t2[0])
        t_max = min(t1[-1], t2[-1])

        if t_max > t_min:
            grille = np.arange(t_min, t_max, 1.0 / FS_NOMINALE)
            y1_s = np.interp(grille, t1, r1)
            y2_s = np.interp(grille, t2, r2)

            df = pd.DataFrame({
                "Timestamp": grille,
                "Temps_s": np.round(grille - grille[0], 4),
                "RSSI_HJ1": np.round(y1_s, 2),
                "RSSI_HJ2": np.round(y2_s, 2),
                "Delta_RSSI": np.round(y1_s - y2_s, 2),
            })
            fichier = "respiration_double_live.csv"
            df.to_csv(fichier, index=False)
            print(f"[OK] Donnees synchronisees enregistrees dans '{fichier}' ({len(df)} points) !")


if __name__ == "__main__":
    lancer_moniteur()
