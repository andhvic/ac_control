#include <ESP8266WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <IRremoteESP8266.h>
#include <IRsend.h>
#include <IRrecv.h>
#include <IRutils.h>

// WiFi & MQTT Configuration
const char* ssid = "Elastic Heart";
const char* password = "87654321";
const char* mqtt_server = "10.156.28.133";

// IR Configuration
const uint16_t kRecvPin = 14;     // GPIO14 (D5) untuk receive
const uint16_t kIrLedPin = 4;     // GPIO4 (D2) untuk transmit
const uint32_t kBaudRate = 115200;

// Status LED
const int statusLED = 2;          // GPIO2 (D4)

WiFiClient espClient;
PubSubClient client(espClient);
IRsend irsend(kIrLedPin);
IRrecv irrecv(kRecvPin);
decode_results results;

bool debugMode = false;

// MQTT Callback
void callback(char* topic, byte* payload, unsigned int length) {
  Serial.println("\n=== MQTT Message Received ===");
  Serial.print("Topic: ");
  Serial.println(topic);

  // Parse JSON
  StaticJsonDocument<256> doc;
  DeserializationError error = deserializeJson(doc, payload, length);

  if (error) {
    Serial.print("JSON Parse Error: ");
    Serial.println(error.c_str());
    return;
  }

  int queue_id = doc["queue_id"];
  const char* hex_code = doc["hex_code"];
  const char* command_type = doc["command_type"];

  Serial.print("Queue ID: ");
  Serial.println(queue_id);
  Serial.print("Hex Code: ");
  Serial.println(hex_code);
  Serial.print("Type: ");
  Serial.println(command_type);

  // Send IR command
  sendLGCommand(String(hex_code));

  // Send acknowledgment
  StaticJsonDocument<128> ack;
  ack["queue_id"] = queue_id;
  ack["status"] = "done";
  ack["timestamp"] = millis();

  char ackBuffer[128];
  serializeJson(ack, ackBuffer);

  if (client.publish("smarthome/ac/ack", ackBuffer)) {
    Serial.println("✓ Acknowledgment sent");
  } else {
    Serial.println("✗ Failed to send ACK");
  }

  Serial.println("=== Command Completed ===\n");
}

void sendLGCommand(String hexCode) {
  // Convert hex string to uint32_t
  uint32_t irCode = strtoul(hexCode.c_str(), NULL, 16);

  // Disable receiver temporarily
  irrecv.disableIRIn();

  // Send using NEC protocol (28 bit)
  irsend.sendNEC(irCode, 28);
  Serial.println("IR sent: 0x" + hexCode);

  // Blink LED
  digitalWrite(statusLED, LOW);
  delay(200);
  digitalWrite(statusLED, HIGH);

  delay(500);

  // Re-enable receiver
  irrecv.enableIRIn();
}

void setup() {
  Serial.begin(kBaudRate);
  delay(1000);

  Serial.println("\n=== Smart AC Control (MQTT) ===");
  Serial.println("Features:");
  Serial.println("1. MQTT Command Receiver");
  Serial.println("2. IR Transmitter (NEC 28-bit)");
  Serial.println("3. IR Receiver (Debug Mode)");
  Serial.println("4. Status LED Indicator");
  Serial.println("===============================\n");

  // Initialize LED
  pinMode(statusLED, OUTPUT);
  digitalWrite(statusLED, HIGH);

  // Initialize IR
  irsend.begin();
  irrecv.enableIRIn();
  Serial.println("✓ IR initialized");

  // Connect WiFi
  connectToWiFi();

  // Setup MQTT
  client.setServer(mqtt_server, 1883);
  client.setCallback(callback);

  Serial.println("\nCommands:");
  Serial.println("  debug  - Toggle IR receive mode");
  Serial.println("  status - Show connection status");
  Serial.println("===============================\n");
}

void connectToWiFi() {
  Serial.print("Connecting to WiFi: ");
  Serial.println(ssid);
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
    Serial.println("\n✓ WiFi Connected!");
    Serial.print("IP: ");
    Serial.println(WiFi.localIP());
  } else {
    Serial.println("\n✗ WiFi Failed!");
  }
}

void reconnectMQTT() {
  while (!client.connected()) {
    Serial.print("Connecting to MQTT...");

    String clientId = "ESP8266-" + String(ESP.getChipId(), HEX);

    if (client.connect(clientId.c_str())) {
      Serial.println("✓ Connected!");

      if (client.subscribe("smarthome/ac/command")) {
        Serial.println("✓ Subscribed to: smarthome/ac/command");
      } else {
        Serial.println("✗ Subscribe failed!");
      }
    } else {
      Serial.print("✗ Failed, rc=");
      Serial.print(client.state());
      Serial.println(" Retrying in 5s...");
      delay(5000);
    }
  }
}

void handleIRReceive() {
  if (irrecv.decode(&results)) {
    // Blink LED when IR detected
    digitalWrite(statusLED, LOW);
    delay(100);
    digitalWrite(statusLED, HIGH);

    Serial.println("\n=== IR Signal Received ===");
    Serial.print("Protocol: ");
    Serial.println(typeToString(results.decode_type));
    Serial.print("Hex: 0x");
    Serial.println(uint64ToString(results.value, HEX));
    Serial.print("Bits: ");
    Serial.println(results.bits);

    Serial.print("Raw (");
    Serial.print(results.rawlen - 1);
    Serial.println(" marks/spaces):");

    for (uint16_t i = 1; i < results.rawlen; i++) {
      Serial.print(results.rawbuf[i] * kRawTick);
      if (i < results.rawlen - 1) Serial.print(", ");
      if (i % 8 == 0) Serial.println();
    }
    Serial.println("\n=========================\n");

    irrecv.resume();
  }
}

void handleSerialCommands() {
  if (Serial.available() > 0) {
    String command = Serial.readStringUntil('\n');
    command.trim();
    command.toLowerCase();

    if (command == "debug") {
      debugMode = !debugMode;
      Serial.print("Debug Mode: ");
      Serial.println(debugMode ? "ON" : "OFF");

      if (debugMode) {
        Serial.println("IR Receiver active - Point remote at sensor");
      } else {
        Serial.println("IR Receiver paused");
      }
    }
    else if (command == "status") {
      Serial.println("\n=== System Status ===");
      Serial.print("WiFi: ");
      Serial.println(WiFi.status() == WL_CONNECTED ? "Connected" : "Disconnected");
      Serial.print("IP: ");
      Serial.println(WiFi.localIP());
      Serial.print("MQTT: ");
      Serial.println(client.connected() ? "Connected" : "Disconnected");
      Serial.print("Debug: ");
      Serial.println(debugMode ? "ON" : "OFF");
      Serial.println("=====================\n");
    }
    else {
      Serial.println("Unknown command!");
      Serial.println("Available: debug, status");
    }
  }
}

void loop() {
  // WiFi check
  if (WiFi.status() != WL_CONNECTED) {
    connectToWiFi();
    return;
  }

  // MQTT check
  if (!client.connected()) {
    reconnectMQTT();
  }
  client.loop();

  // IR receive in debug mode
  if (debugMode) {
    handleIRReceive();
  }

  // Serial commands
  handleSerialCommands();

  delay(50);
}