"""
========================================================================================
ANALYSE AUTOMATIQUE - rythme respiratoire et apnees a partir des 5 CSV de balises
========================================================================================
Fonctionne avec les CSV du PC ou du UNO Q (colonne Timestamp). Rien a regler.

Methode (developpee sur les sessions du 26 nov, testee sur celles du 3 dec) :
  1. Nettoyage : interpolation 20 Hz, filtre de Hampel (pics isoles), bande 0,05-1,5 Hz.
  2. CALIBRATION par balise : le bruit de fond de chaque balise est estime sur toute la
     session puis retire de son spectre (blanchiment). C'est ce qui corrige la derive lente.
  3. Rythme : spectres sur fenetres de 50 s (pas 2 s), somme des 5 balises,
     renfort des harmoniques, puis suivi dans le temps (Viterbi) qui evite les sauts.
     Resultat sur les sessions de test : 9 blocs sur 12 a +-1 resp/min.
  4. Apnees : modele logistique sur l'energie et la periodicite de chaque balise.
     ATTENTION : a peine mieux que le hasard (12/25 contre 8,4 attendus, p = 0,06).
     A prendre comme une indication, pas comme une detection fiable.

Usage :
    python analyse_auto.py 2026-12-03_unoq_colle_complet_r1_16h16
    python analyse_auto.py 2026-12-03_unoq_colle_complet_r1_16h16 --protocole 2026-12-03_unoq_colle_complet_r1_16h15_protocole.csv
  (le premier argument est le debut commun des 5 fichiers, sans _hj180.csv)
Ecrit : <prefixe>_analyse.png et <prefixe>_rythme.csv
Le fichier modele.json doit etre dans le meme dossier.
========================================================================================
"""
import argparse, json, os, sys
import numpy as np, pandas as pd
from scipy.signal import butter, filtfilt, medfilt, welch, detrend
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

B = ['hj180', 'hj2', 'hj3', 'hj4', 'hj5']
FS = 20
FGRID = np.arange(4.2, 24.01, 0.1) / 60


def charger(prefixe):
    D = {}
    for b in B:
        f = f"{prefixe}_{b}.csv"
        if not os.path.exists(f):
            sys.exit(f"[ERREUR] fichier introuvable : {f}")
        D[b] = pd.read_csv(f)
    t0 = max(D[b].Timestamp.iloc[0] for b in B) + 1
    t1 = min(D[b].Timestamp.iloc[-1] for b in B)
    g = np.arange(t0, t1, 1 / FS)
    bb, aa = butter(3, [0.05 / (FS / 2), 1.5 / (FS / 2)], 'band')
    X = {}
    for b in B:
        x = medfilt(np.interp(g, D[b].Timestamp, D[b].RSSI.astype(float)), 5)
        med = pd.Series(x).rolling(4 * FS, center=True, min_periods=FS).median().values
        mad = pd.Series(np.abs(x - med)).rolling(4 * FS, center=True, min_periods=FS).median().values * 1.4826 + 0.5
        x = np.where(np.abs(x - med) > 4 * mad, med, x)
        X[b] = filtfilt(bb, aa, x)
    return g, X


def spectres(g, X, W, pas=2.0):
    cs = np.arange(g[0] + W / 2, g[-1] - W / 2, pas)
    S = []
    for c in cs:
        m = (g >= c - W / 2) & (g < c + W / 2)
        ligne = []
        for b in B:
            f, P = welch(detrend(X[b][m]), fs=FS, nperseg=m.sum(), nfft=8192)
            ligne.append(np.interp(FGRID, f, P))
        S.append(ligne)
    return cs, np.array(S)


def suivre(S, p, lam, wh, fmin, h):
    Pn = S / S.sum(2, keepdims=True)
    if wh:
        Pn = Pn / np.median(Pn, 0, keepdims=True)
        Pn = Pn / Pn.sum(2, keepdims=True)
    q = Pn.max(2) / np.median(Pn, 2)
    comb = (q[:, :, None] ** p * Pn).sum(1)
    rpm = FGRID * 60
    comb[:, rpm < fmin] = 1e-9
    if h > 0:
        comb = comb + h * np.array([np.interp(2 * FGRID, FGRID, c, right=0) for c in comb])
    comb /= comb.sum(1, keepdims=True)
    L = np.log(comb + 1e-12)
    n, K = L.shape
    cout = L[0].copy(); bp = np.zeros((n, K), int)
    J = lam * np.abs(rpm[:, None] - rpm[None, :])
    for i in range(1, n):
        M = cout[None, :] - J
        bp[i] = np.argmax(M, 1)
        cout = M[np.arange(K), bp[i]] + L[i]
    chemin = np.zeros(n, int); chemin[-1] = np.argmax(cout)
    for i in range(n - 1, 0, -1):
        chemin[i - 1] = bp[i][chemin[i]]
    nettete = comb.max(1) / np.median(comb, 1)
    return rpm[chemin], nettete, Pn


def caracteristiques_apnee(g, X, cs, est, Pn):
    bb, aa = butter(3, [0.08 / 10, 0.7 / 10], 'band')
    Y = {b: filtfilt(bb, aa, X[b]) for b in B}
    f_t = np.interp(g, cs, est) / 60
    q = (Pn.max(2) / np.median(Pn, 2)).mean(0); w = q / q.sum()
    t = np.arange(g[0] + 5, g[-1] - 5, 1.0)
    R, Lk = [], []
    ph = 2 * np.pi * np.cumsum(f_t) / FS
    for b in B:
        rms = pd.Series(Y[b] ** 2).rolling(8 * FS, center=True, min_periods=4 * FS).mean().pow(0.5).values
        r = np.log(np.interp(t, g, rms) + 1e-6); R.append(r - np.median(r))
        c = pd.Series(Y[b] * np.cos(ph)).rolling(10 * FS, center=True, min_periods=5 * FS).mean().values
        s = pd.Series(Y[b] * np.sin(ph)).rolling(10 * FS, center=True, min_periods=5 * FS).mean().values
        l = np.log(np.interp(t, g, np.hypot(c, s)) + 1e-6); Lk.append(l - np.median(l))
    Rm, Lm = np.array(R), np.array(Lk)
    F = np.c_[(w[:, None] * Rm).sum(0), np.median(Rm, 0), Rm.min(0), Rm.max(0),
              (w[:, None] * Lm).sum(0), np.median(Lm, 0), Lm.max(0), Rm.std(0)]
    F = np.c_[F, pd.DataFrame(F).rolling(5, center=True, min_periods=1).mean().values]
    return t, F


def evenements(t, p, seuil):
    on = p > seuil; ev = []; i = 0
    while i < len(on):
        if on[i]:
            j = i
            while j < len(on) and on[j]:
                j += 1
            ev.append([t[i], t[j - 1]]); i = j
        else:
            i += 1
    fus = []
    for e in ev:
        if fus and e[0] - fus[-1][1] <= 2:
            fus[-1][1] = e[1]
        else:
            fus.append(e)
    return [e for e in fus if 6 <= e[1] - e[0] <= 25]


def segments(cs, est, net):
    """Regroupe les fenetres successives de rythme proche (+-1) en blocs d'au moins 20 s."""
    blocs = []; debut = 0
    for i in range(1, len(est) + 1):
        if i == len(est) or abs(est[i] - np.median(est[debut:i])) > 1.0:
            if cs[i - 1] - cs[debut] >= 20:
                blocs.append((cs[debut], cs[i - 1], float(np.median(est[debut:i])), float(np.median(net[debut:i]))))
            debut = i
    return blocs


def main():
    ap = argparse.ArgumentParser(description="Analyse automatique rythme + apnees")
    ap.add_argument("prefixe")
    ap.add_argument("--protocole", default=None)
    a = ap.parse_args()
    mod = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "modele.json")))
    r = mod['rate']; m = mod['apnee']
    g, X = charger(a.prefixe)
    cs, S = spectres(g, X, r['W'])
    est, net, Pn = suivre(S, r['p'], r['lam'], r['wh'], r['fmin'], r['h'])
    t, F = caracteristiques_apnee(g, X, cs, est, Pn)
    z = ((F - np.array(m['mean'])) / np.array(m['scale'])) @ np.array(m['coef']) + m['intercept']
    proba = pd.Series(1 / (1 + np.exp(-z))).rolling(5, center=True, min_periods=1).median().values
    ev = evenements(t, proba, m['seuil'])

    import datetime as dtm
    hm = lambda ts: dtm.datetime.fromtimestamp(ts).strftime('%H:%M:%S')
    print(f"Enregistrement : {hm(g[0])} -> {hm(g[-1])}")
    print("\nRYTHMES DETECTES (blocs stables d'au moins 20 s) :")
    for d, f, rp, n in segments(cs, est, net):
        print(f"  {hm(d)} - {hm(f)}   {rp:5.1f} resp/min   (nettete {n:.0f})")
    print("\nAPNEES POSSIBLES (indicatif, fiabilite faible) :")
    for e in ev:
        print(f"  {hm(e[0])} - {hm(e[1])}  ({e[1]-e[0]:.0f} s)")
    if not ev:
        print("  aucune")
    pd.DataFrame({'Timestamp_centre': cs, 'rythme_rpm': est, 'nettete': net}).to_csv(f"{a.prefixe}_rythme.csv", index=False)

    fig, ax = plt.subplots(2, 1, figsize=(13, 7), sharex=True)
    tt = lambda x: (np.asarray(x) - g[0])
    if a.protocole:
        P = pd.read_csv(a.protocole)
        T0 = P.Debut_Timestamp if 'Debut_Timestamp' in P else P.Debut_Temps_s
        T1 = P.Fin_Timestamp if 'Fin_Timestamp' in P else P.Fin_Temps_s
        for d, f, ph, rp in zip(T0, T1, P.Phase, P.get('Rythme_rpm', pd.Series([0] * len(P)))):
            if ph == 'APNEE':
                for x in ax: x.axvspan(tt(d), tt(f), color='#e8590c', alpha=0.25)
            elif rp > 0:
                ax[0].plot([tt(d), tt(f)], [rp, rp], color='#2f9e44', lw=6, alpha=0.5, solid_capstyle='butt')
    ax[0].plot(tt(cs), est, 'o-', color='#1971c2', ms=3, lw=1, label='rythme mesure')
    ax[0].set_ylabel('resp/min'); ax[0].set_ylim(0, 25); ax[0].grid(alpha=0.3)
    ax[0].set_title("Rythme : bleu = mesure ; vert = vrai rythme (si protocole) ; orange = vraies apnees")
    ax[1].plot(tt(t), proba, color='k'); ax[1].axhline(m['seuil'], ls='--', color='r')
    for e in ev: ax[1].axvspan(tt(e[0]), tt(e[1]), ymin=0, ymax=0.1, color='r')
    ax[1].set_ylabel('probabilite apnee'); ax[1].set_xlabel('temps depuis le debut (s)'); ax[1].grid(alpha=0.3)
    fig.tight_layout(); fig.savefig(f"{a.prefixe}_analyse.png", dpi=90)
    print(f"\n-> {a.prefixe}_analyse.png et {a.prefixe}_rythme.csv")


if __name__ == "__main__":
    main()
