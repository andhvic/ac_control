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

// MQTT Topics
#define MQTT_TOPIC_COMMAND "smarthome/ac/command"
#define MQTT_TOPIC_STATUS "smarthome/ac/status"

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

// ✅ Current AC State (Track locally)
struct ACState {
  String power = "OFF";
  String mode = "";
  int temp = 24;
  String fan_speed = "Medium";
  String jet_mode = "OFF";
  String swing = "OFF";
} currentState;

// MQTT Callback
void callback(char* topic, byte* payload, unsigned int length) {
  Serial.println("\n=== MQTT Message Received ===");
  Serial.print("Topic: ");
  Serial.println(topic);

  // Parse JSON
  StaticJsonDocument<512> doc;
  DeserializationError error = deserializeJson(doc, payload, length);

  if (error) {
    Serial.print("JSON Parse Error: ");
    Serial.println(error.c_str());
    publishStatusUpdate(false);  // Notify failure
    return;
  }

  const char* hex_code = doc["hex_code"];
  JsonObject expected_state = doc["expected_state"];

  Serial.print("Hex Code: ");
  Serial.println(hex_code);

  // ✅ Send IR command
  bool success = sendLGCommand(String(hex_code));

  if (success) {
    // ✅ Update local state dari expected_state
    if (expected_state.containsKey("power")) {
      currentState.power = expected_state["power"].as<String>();
    }
    if (expected_state.containsKey("mode")) {
      currentState.mode = expected_state["mode"].as<String>();
    }
    if (expected_state.containsKey("temp")) {
      currentState.temp = expected_state["temp"];
    }
    if (expected_state.containsKey("fan_speed")) {
      currentState.fan_speed = expected_state["fan_speed"].as<String>();
    }
    if (expected_state.containsKey("jet_mode")) {
      currentState.jet_mode = expected_state["jet_mode"].as<String>();
    }
    if (expected_state.containsKey("swing")) {
      currentState.swing = expected_state["swing"].as<String>();
    }

    // ✅ Publish updated state ke Flask
    publishStatusUpdate(true);
  } else {
    // ❌ Command failed
    publishStatusUpdate(false);
  }

  Serial.println("=== Command Completed ===\n");
}

// ✅ Send IR Command with error handling
bool sendLGCommand(String hexCode) {
  // Convert hex string to uint32_t
  uint32_t irCode = strtoul(hexCode.c_str(), NULL, 16);

  if (irCode == 0) {
    Serial.println("✗ Invalid hex code!");
    return false;
  }

  // Disable receiver temporarily
  irrecv.disableIRIn();

  // Send using NEC protocol (28 bit)
  irsend.sendNEC(irCode, 28);
  Serial.println("✓ IR sent: 0x" + hexCode);

  // Blink LED
  digitalWrite(statusLED, LOW);
  delay(200);
  digitalWrite(statusLED, HIGH);

  delay(500);

  // Re-enable receiver
  irrecv.enableIRIn();

  return true;
}

// ✅ Publish AC state to Flask
void publishStatusUpdate(bool success) {
  StaticJsonDocument<256> statusDoc;

  statusDoc["success"] = success;
  statusDoc["power"] = currentState.power;
  statusDoc["mode"] = currentState.mode;
  statusDoc["temp"] = currentState.temp;
  statusDoc["fan_speed"] = currentState.fan_speed;
  statusDoc["jet_mode"] = currentState.jet_mode;
  statusDoc["swing"] = currentState.swing;
  statusDoc["timestamp"] = millis();

  char statusBuffer[256];
  serializeJson(statusDoc, statusBuffer);

  if (client.publish(MQTT_TOPIC_STATUS, statusBuffer, true)) {  // retained = true
    Serial.println("✓ Status published to Flask");
    Serial.print("State: ");
    Serial.println(statusBuffer);
  } else {
    Serial.println("✗ Failed to publish status");
  }
}

void setup() {
  Serial.begin(kBaudRate);
  delay(1000);

  Serial.println("\n=== Smart AC Control (MQTT) ===");
  Serial.println("Features:");
  Serial.println("1. MQTT Command Receiver");
  Serial.println("2. IR Transmitter (NEC 28-bit)");
  Serial.println("3. State Publisher (to Flask)");
  Serial.println("4. IR Receiver (Debug Mode)");
  Serial.println("5. Status LED Indicator");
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
  Serial.println("  status - Show connection & AC status");
  Serial.println("  sync   - Publish current state to Flask");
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

      // Subscribe to command topic
      if (client.subscribe(MQTT_TOPIC_COMMAND)) {
        Serial.println("✓ Subscribed to: " + String(MQTT_TOPIC_COMMAND));
      } else {
        Serial.println("✗ Subscribe failed!");
      }

      // ✅ Publish initial state after reconnect
      publishStatusUpdate(true);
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
      Serial.println("\n=== AC State ===");
      Serial.print("Power: ");
      Serial.println(currentState.power);
      Serial.print("Mode: ");
      Serial.println(currentState.mode);
      Serial.print("Temp: ");
      Serial.println(currentState.temp);
      Serial.print("Fan: ");
      Serial.println(currentState.fan_speed);
      Serial.print("Jet: ");
      Serial.println(currentState.jet_mode);
      Serial.print("Swing: ");
      Serial.println(currentState.swing);
      Serial.println("=====================\n");
    }
    else if (command == "sync") {
      Serial.println("Publishing current state...");
      publishStatusUpdate(true);
    }
    else {
      Serial.println("Unknown command!");
      Serial.println("Available: debug, status, sync");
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