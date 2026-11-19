#include <Arduino.h>
#include <BLEPeripheral.h>

/*
 * ==============================================================================
 * FIRMWARE STREAMING RESPIRATOIRE POUR NORDIC nRF52811 (MODULE HJ-180IMH-11)
 * ==============================================================================
 *  - Service UUID : 180D
 *  - Caracteristique : 2A37 (BLENotify, entier 32 bits signe little-endian)
 *  - Cadence : 40 Hz (toutes les 25 ms)
 *  - Mesure : RSSI direct materiel de la puce Nordic nRF52811
 * ==============================================================================
 */

#ifndef PIN_LED_STATUT
#define PIN_LED_STATUT 16  // GPIO P0.16 (broche 15 du boitier HJ-180IMH-11)
#endif

// Peripherique BLE
BLEPeripheral blePeripheral = BLEPeripheral();

// Service et Caracteristique
BLEService rssiService = BLEService("180D");
BLEIntCharacteristic rssiChar = BLEIntCharacteristic("2A37", BLERead | BLENotify);

const unsigned long PERIODE_ECH_MS = 25; // 40 Hz -> 25 ms
unsigned long dernier_envoi_ms = 0;

void setup() {
  pinMode(PIN_LED_STATUT, OUTPUT);
  digitalWrite(PIN_LED_STATUT, LOW);

  blePeripheral.setLocalName("HJ2_Respiration");
  blePeripheral.setAdvertisedServiceUuid(rssiService.uuid());

  blePeripheral.addAttribute(rssiService);
  blePeripheral.addAttribute(rssiChar);

  rssiChar.setValue(0);

  blePeripheral.begin();
}

void loop() {
  blePeripheral.poll();

  if (blePeripheral.connected()) {
    digitalWrite(PIN_LED_STATUT, HIGH);

    unsigned long maintenant = millis();
    if (maintenant - dernier_envoi_ms >= PERIODE_ECH_MS) {
      dernier_envoi_ms = maintenant;

      int rssi_actuel = blePeripheral.rssi();
      if (rssi_actuel < 0 && rssi_actuel >= -127) {
        rssiChar.setValue(rssi_actuel);
      }
    }
  } else {
    digitalWrite(PIN_LED_STATUT, LOW);
  }
}
