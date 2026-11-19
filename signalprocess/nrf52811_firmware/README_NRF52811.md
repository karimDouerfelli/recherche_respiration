# Firmware Streaming Respiratoire pour Nordic nRF52811 (Module HJ-180IMH-11)

Ce projet est la copie conforme et optimisée du code de l'Arduino Nano 33, adaptée pour le microcontrôleur **Nordic Semiconductor nRF52811** monté dans le boîtier ultra-compact **HJ-180IMH-11** (HJSIP).

---

## 📡 1. Protocole BLE identique à 100 %

Le firmware utilise exactement les mêmes identifiants Bluetooth que votre ancien système pour garantir une compatibilité totale avec vos scripts Python (`poumons-5pos.py`, `moniteur_hopital_live.py`, etc.) :

| Paramètre | Valeur | Rôle |
|---|---|---|
| **Nom de la balise** | `HJ180_Respiration` *(ou `Nano_Respiration`)* | Détecté automatiquement par Python |
| **Service UUID** | `180D` | Service standard conteneur |
| **Caractéristique** | `2A37` | Propriétés `BLERead` et `BLENotify` |
| **Type de données** | Entier 32 bits signé (dBm) | `struct.unpack("<i", data)[0]` |
| **Cadence matérielle** | **40 Hz** (25 ms) | Échantillonnage régulier sans gigue |

---

## 🔌 2. Connexions de programmation SWD (Boîtier HJ-180IMH-11)

Le module nRF52811 ne dispose pas de port USB direct, il se programme via son interface **SWD** (Serial Wire Debug) avec 4 fils reliés à votre sonde (J-Link, ST-Link, ou CMSIS-DAP) :

| Broche HJ-180IMH-11 | Signal nRF52811 | Connexion au programmateur |
|:---:|:---:|---|
| **Broche 1** | `SWDCLK` | Broche **SWDCLK** (Horloge) |
| **Broche 17** | `SWDIO` | Broche **SWDIO** (Données) |
| **Broche 7** | `VCC_IN` | Alimentation **3.3V** (1.7V à 3.6V max) |
| **Broche 21** | `GND` | Masse commune **GND** |
| *(Optionnel)* | `P0.21 / RESET` (Broche 18) | Broche **RESET** (souvent optionnel) |
| *(Témoin)* | `P0.16` (Broche 15) | LED de statut verte (Allumée = Connecté) |

---

## 🛠️ 3. Comment compiler et téléverser

### Option A — Avec PlatformIO (dans VS Code) :
1. Ouvrez ce dossier dans VS Code (`Fichier > Ouvrir le dossier...`).
2. Branchez votre programmateur SWD (J-Link ou ST-Link).
3. Cliquez sur le bouton **Build** (✓) puis **Upload** (→) de PlatformIO.

### Option B — Avec Arduino IDE :
1. Installez le support des cartes nRF52 via le gestionnaire de cartes (*Adafruit nRF52* ou *Arduino Mbed OS nRF52840/nRF52811*).
2. Ouvrez le fichier `src/main.cpp`.
3. Sélectionnez le programmateur SWD et cliquez sur **Téléverser**.
