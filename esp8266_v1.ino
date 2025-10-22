void sendLGCommand(String hexCode) {
  // Convert hex string to uint32_t using strtoul
  uint32_t irCode = strtoul(hexCode.c_str(), NULL, 16);

  // Disable receiver temporarily
  irrecv.disableIRIn();

  // Send using LG protocol (28 bit) - otomatis tambah 0x
  irsend.sendNEC(irCode, 28);
  Serial.println("IR sent: 0x" + hexCode);#include <ESP8266WiFi.h>
  #include <ESP8266HTTPClient.h>
  #include <ArduinoJson.h>
  #include <IRremoteESP8266.h>
  #include <IRsend.h>
  #include <IRrecv.h>
  #include <IRutils.h>

  // WiFi credentials
  const char* ssid = "Elastic Heart";
  const char* password = "87654321";

  // Flask server
  const char* serverURL = "http://10.156.28.133:5000";

  // IR setup - LG PROTOCOL
  #define IR_LED 4      // GPIO4 (D2) → IR LED
  #define IR_RECV 14    // GPIO14 (D5) → HX1838 Receiver

  IRsend irsend(IR_LED);
  IRrecv irrecv(IR_RECV);
  decode_results results;

  // Timing
  unsigned long lastCheck = 0;
  const unsigned long checkInterval = 2000;

  // Status LED
  const int statusLED = 2; // GPIO2 (D4)

  void setup() {
    Serial.begin(115200);
    delay(1000);

    Serial.println("Starting ESP8266 AC Control...");

    // Initialize IR
    irsend.begin();
    irrecv.enableIRIn();

    // Initialize LED
    pinMode(statusLED, OUTPUT);
    digitalWrite(statusLED, HIGH); // LED off

    // Connect WiFi
    connectToWiFi();

    Serial.println("ESP8266 Ready! LED will blink when IR detected.");
  }

  void loop() {
    // Check for IR signals and blink LED
    if (irrecv.decode(&results)) {
      // Blink LED when IR received
      digitalWrite(statusLED, LOW);  // LED on
      delay(100);
      digitalWrite(statusLED, HIGH); // LED off

      Serial.print("IR detected: ");
      Serial.println(results.value, HEX);

      irrecv.resume();
    }

    // Check WiFi
    if (WiFi.status() != WL_CONNECTED) {
      connectToWiFi();
      return;
    }

    // Check Flask commands
    if (millis() - lastCheck >= checkInterval) {
      checkForCommands();
      lastCheck = millis();
    }

    delay(50);
  }

  void connectToWiFi() {
    Serial.print("Connecting to WiFi...");
    WiFi.begin(ssid, password);

    int attempts = 0;
    while (WiFi.status() != WL_CONNECTED && attempts < 30) {
      delay(500);
      Serial.print(".");
      digitalWrite(statusLED, !digitalRead(statusLED));
      attempts++;
    }

    if (WiFi.status() == WL_CONNECTED) {
      digitalWrite(statusLED, HIGH);
      Serial.println("\nWiFi connected!");
      Serial.print("IP: ");
      Serial.println(WiFi.localIP());
    } else {
      Serial.println("\nWiFi failed!");
    }
  }

  void checkForCommands() {
    WiFiClient client;
    HTTPClient http;

    String url = String(serverURL) + "/next";
    http.begin(client, url);

    int httpResponseCode = http.GET();

    if (httpResponseCode == 200) {
      String response = http.getString();

      DynamicJsonDocument doc(1024);
      DeserializationError error = deserializeJson(doc, response);

      if (!error) {
        int queueId = doc["id"];
        String hexCode = doc["hex_code"];

        Serial.println("Sending: " + hexCode);

        // Send IR using LG protocol (28 bit)
        sendLGCommand(hexCode);

        // Mark as done
        markCommandDone(queueId);
      }
    }

    http.end();
  }

  void sendLGCommand(String hexCode) {
    // Convert hex to number
    uint32_t irCode = 0;

    if (hexCode.startsWith("0x")) hexCode = hexCode.substring(2);

    for (int i = 0; i < hexCode.length(); i++) {
      char c = hexCode.charAt(i);
      irCode *= 16;
      if (c >= '0' && c <= '9') {
        irCode += (c - '0');
      } else if (c >= 'A' && c <= 'F') {
        irCode += (c - 'A' + 10);
      } else if (c >= 'a' && c <= 'f') {
        irCode += (c - 'a' + 10);
      }
    }

    // Disable receiver temporarily
    irrecv.disableIRIn();

    // Send using LG protocol (28 bit)
    irsend.sendLG2(irCode, 28);
    Serial.println("IR sent: " + hexCode);

    // Blink LED
    digitalWrite(statusLED, LOW);
    delay(200);
    digitalWrite(statusLED, HIGH);

    delay(500); // Wait a bit

    // Re-enable receiver
    irrecv.enableIRIn();
  }

  void markCommandDone(int queueId) {
    WiFiClient client;
    HTTPClient http;

    String url = String(serverURL) + "/done/" + String(queueId);
    http.begin(client, url);
    http.POST("");
    http.end();
  }

  // Blink LED
  digitalWrite(statusLED, LOW);
  delay(200);
  digitalWrite(statusLED, HIGH);

  delay(500);

  // Re-enable receiver
  irrecv.enableIRIn();
}