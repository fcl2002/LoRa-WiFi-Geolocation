#include <WiFi.h>
#include <HardwareSerial.h>

// === CONFIGURATION ===
#define LORA_RX 16  // ESP32 RX2 <- E5 TX
#define LORA_TX 17  // ESP32 TX2 -> E5 RX
#define SEND_INTERVAL_MS 12000

HardwareSerial LORA(2);
unsigned long lastSend = 0;

// Flush E5 input buffer
void flushE5Input() {
  while (LORA.available()) LORA.read();
}

// Send AT command and wait for expected response
bool sendE5Command(const String& cmd, const String& expected, uint32_t timeout = 3000) {
  flushE5Input();
  LORA.print(cmd + "\r\n");
  Serial.print(">> "); Serial.println(cmd);

  uint32_t start = millis();
  String response;

  while (millis() - start < timeout) {
    while (LORA.available()) {
      char c = LORA.read();
      response += c;
      if (response.indexOf(expected) >= 0) {
        Serial.print("<< "); Serial.println(response);
        return true;
      }
    }
  }
  Serial.print("<< (timeout) "); Serial.println(response);
  return false;
}

// Send HEX payload via LoRa
bool sendE5HexPayload(const String& hex) {
  String cmd = "AT+MSGHEX=" + hex;
  flushE5Input();
  LORA.print(cmd + "\r\n");
  Serial.print(">> "); Serial.println(cmd);

  uint32_t start = millis();
  String response;
  while (millis() - start < 15000) {
    while (LORA.available()) {
      char c = LORA.read();
      response += c;
      if (response.indexOf("Done") >= 0 || response.indexOf("+MSGHEX: Done") >= 0) {
        Serial.print("<< "); Serial.println(response);
        return true;
      }
    }
  }
  Serial.print("<< (timeout) "); Serial.println(response);
  return false;
}

// Send hex string (MAC: 6 bytes + RSSI: 1 byte)
String encodeWiFiScanToHex() {
  struct APInfo {
    uint8_t bssid[6];
    int rssi;
  };

  std::vector<APInfo> aps;

  // scan ativo, incluindo redes ocultas
  int n = WiFi.scanNetworks(/*async=*/false, /*show_hidden=*/true);
  Serial.printf("[SCAN] Encontradas %d redes\n", n);

  for (int i = 0; i < n; i++) {
    uint8_t* bssid = WiFi.BSSID(i);
    if (!bssid) continue;

    // opcional: pular MACs locais (bit de local-admin)
    if (bssid[0] & 0x02) continue;

    APInfo ap;
    memcpy(ap.bssid, bssid, 6);
    ap.rssi = WiFi.RSSI(i);
    aps.push_back(ap);
  }

  if (aps.empty()) {
    Serial.println("[SCAN] Nenhum AP válido encontrado");
    return "";
  }

  // ordenar por RSSI (mais forte primeiro)
  std::sort(aps.begin(), aps.end(), [](const APInfo &a, const APInfo &b) {
    return a.rssi > b.rssi;
  });

  // manter só os 5 mais fortes
  if (aps.size() > 5) aps.resize(5);

  auto byteToHex = [](uint8_t b) {
    const char* d = "0123456789ABCDEF";
    String s;
    s += d[b >> 4];
    s += d[b & 0x0F];
    return s;
  };

  String hex;
  for (const auto& ap : aps) {
    // 6 bytes de MAC
    for (int i = 0; i < 6; i++) {
      hex += byteToHex(ap.bssid[i]);
    }
    // 1 byte de RSSI (como int8)
    hex += byteToHex((uint8_t)(int8_t)ap.rssi);
  }

  // debug: tamanho final
  int bytesLen = hex.length() / 2;
  Serial.printf("[PAYLOAD HEX] %s\n", hex.c_str());
  Serial.printf("[PAYLOAD BYTES] %d bytes\n", bytesLen);

  return hex;
}


void setup() {
  Serial.begin(115200);
  WiFi.mode(WIFI_STA);
  WiFi.disconnect(true);
  delay(100);

  LORA.begin(9600, SERIAL_8N1, LORA_RX, LORA_TX);
  delay(2000);

  sendE5Command("AT", "OK");
  sendE5Command("AT+JOIN", "Done", 10000);
}

void loop() {
  if (millis() - lastSend < SEND_INTERVAL_MS) return;
  lastSend = millis();

  Serial.println("[SCAN] Starting WiFi scan...");
  String payloadHex = encodeWiFiScanToHex();
  Serial.println("[HEX PAYLOAD] " + payloadHex);

  if (!sendE5HexPayload(payloadHex)) {
    Serial.println("[ERROR] Failed to send LoRa message");
  }
}
