import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.signal import butter, filtfilt, savgol_filter, find_peaks

# ==============================================================================
# 1. CHARGEMENT ET NORMALISATION DU SIGNAL
# ==============================================================================
df = pd.read_csv("respiration_hj180_testeffortcentre.csv")
t = df["Timestamp"].values
t = t - t[0]
rssi_brut = df["RSSI"].values
fs = len(t) / t[-1]
print(f"Fréquence d'échantillonnage : {fs:.2f} Hz")

# ==============================================================================
# 2. ÉCRÊTAGE DES DROPOUTS ET LISSAGE SAVITZKY-GOLAY
# ==============================================================================
# Élimine les chutes transitoires aberrantes (-100 dBm)
mediane_globale = np.median(rssi_brut)
ecart_type_brut = np.std(rssi_brut)
rssi_clippe = np.clip(
    rssi_brut,
    mediane_globale - 1.5 * ecart_type_brut,
    mediane_globale + 1.5 * ecart_type_brut,
)

# Lissage polynomial cubique pour éliminer les pas d'escalier de 1 dB
rssi_propre = savgol_filter(rssi_clippe, window_length=25, polyorder=3)


# ==============================================================================
# 3. FILTRAGE PASSE-BANDE (PHYSIOLOGIQUE)
# ==============================================================================
def filtre_passe_bande(data, lowcut, highcut, fs, order=3):
    nyq = 0.5 * fs
    b, a = butter(order, [lowcut / nyq, highcut / nyq], btype="band")
    return filtfilt(b, a, data)

# 0.15 - 0.45 Hz = 9 à 27 respirations/min (évite les doubles bosses et faux pics)
sig_resp_brut = filtre_passe_bande(rssi_propre, 0.15, 0.45, fs, order=3)
sig_cardiaque = filtre_passe_bande(rssi_propre, 0.50, 10.00, fs, order=3)

# Signal respiratoire continu conservé sans écrasement
sig_respiration = sig_resp_brut


"""
# ==============================================================================
# 4. BLOC NON UTILISÉ : NOISE GATE D'APNÉE (CONSERVÉ ENTRE GUILLEMETS)
# ==============================================================================
# Ce bloc servait à écraser la courbe à 0 lors des tests d'apnée volontaire.
# Désactivé ici car il effaçait la respiration normale quand l'amplitude était faible.

fenetre_echantillons = int(4.5 * fs)
std_locale = pd.Series(sig_resp_brut).rolling(window=fenetre_echantillons, min_periods=1, center=True).std()
energie_lisse = std_locale.rolling(window=int(fs), min_periods=1, center=True).mean().values

seuil_activation = 1.3
masque_respiration = energie_lisse > seuil_activation
masque_adouci = pd.Series(masque_respiration.astype(float)).rolling(window=int(fs*1.5), min_periods=1, center=True).mean().values
sig_respiration = sig_resp_brut * masque_adouci
"""


# ==============================================================================
# 5. CALCUL DES RYTHMES
# ==============================================================================

# A. Respiration (distance minimale de 2.0s = max 30 resp/min pour éviter les rebonds)
peaks_resp, _ = find_peaks(sig_respiration, distance=int(fs * 2.0), prominence=0.3)
if len(peaks_resp) > 1:
    rythme_resp = 60 / np.mean(np.diff(t[peaks_resp]))
    etat_resp = "NORMAL"
    couleur_resp = "white"
else:
    rythme_resp = 0.0
    etat_resp = "⚠️ APNÉE DÉTECTÉE"
    couleur_resp = "red"

# B. Cardiaque (Détection par Autocorrélation Temporelle)
limite_card = np.std(sig_cardiaque) * 0.8
sig_card_propre = np.clip(sig_cardiaque, -limite_card, limite_card)

correlation = np.correlate(sig_card_propre, sig_card_propre, mode="full")
correlation = correlation[len(correlation) // 2:] 

min_lag = int(fs * 0.4)  # 150 BPM
max_lag = int(fs * 1.5)  # 40 BPM
zone_recherche = correlation[min_lag:max_lag]

if len(zone_recherche) > 0 and np.max(zone_recherche) > 0:
    lag_max = np.argmax(zone_recherche) + min_lag
    rythme_card = 60.0 / (lag_max / fs)
    etat_card = f"{rythme_card:.1f} BPM (AutoCorr)"
    couleur_card = "white"
else:
    rythme_card = 0.0
    etat_card = "⚠️ RECHERCHE..."
    couleur_card = "orange"


# ==============================================================================
# 6. AFFICHAGE BIOMÉDICAL (3 GRAPHES)
# ==============================================================================
plt.style.use("dark_background")
fig, axs = plt.subplots(3, 1, figsize=(12, 10), sharex=True)

# Graphe 1 : Radio brut et lissage Savitzky-Golay
axs[0].plot(t, rssi_brut, color="dimgray", alpha=0.5, label="RSSI Brut (Escalier)")
axs[0].plot(t, rssi_propre, color="white", linewidth=1.2, label="RSSI Lissé (Savitzky-Golay)")
axs[0].set_ylabel("Puissance (dBm)")
axs[0].set_title("1. Signal Radio (Correction de Quantification)")
axs[0].legend(loc="lower right")

# Graphe 2 : Courbe Respiratoire épurée
axs[1].plot(t, sig_respiration, color="#007acc", linewidth=2)
if len(peaks_resp) > 0:
    axs[1].plot(t[peaks_resp], sig_respiration[peaks_resp], "x", color="red", markersize=8)
axs[1].set_ylabel("Amplitude (dB)")
titre_resp = axs[1].set_title(f"2. Respiration | Rythme : {rythme_resp:.1f} resp/min | {etat_resp}")
titre_resp.set_color(couleur_resp)

# Graphe 3 : Rythme Cardiaque
axs[2].plot(t, sig_cardiaque, color="#d9534f", linewidth=1.2)
axs[2].set_ylabel("Amplitude (dB)")
axs[2].set_xlabel("Temps (secondes)")
titre_card = axs[2].set_title(f"3. Cardiaque | {etat_card}")
titre_card.set_color(couleur_card)

plt.tight_layout()
plt.show()
