# Devices: ask the deck from anything

A modded calculator, an Arduino with a 16×2 LCD, an ESP32, a LoRa radio a few km away, an old phone over SMS,
a smart-home hub: if it can send a line of text, it can get an answer.

Set them up with **`/devices`** in the chat. They run while liagent serves: `/web`, `liagent --serve` or
`liagent --service`.

| Link | Good for | Range |
|---|---|---|
| **HTTP** `GET /ask` | ESP32 / ESP8266 inside a calculator, anything with Wi-Fi | your Wi-Fi (Tailscale: anywhere) |
| **Serial** (USB, Pi UART, Bluetooth) | calculator through an Arduino, Arduino + LCD, Meshtastic node | a cable / ~10 m |
| **LoRa** RYLR998 / RYLR896 | a pocket device far from the deck, no internet | 1–5 km in town, more in line of sight |
| **SMS** via a GSM modem | any phone, even a push-button one | anywhere with mobile coverage |
| **TCP** `nc deck 8767` | retro computers, quick tests | your network |
| **MQTT** | Home Assistant, Node-RED, IoT boards | wherever the broker is |

**How answers are fitted to the device**
- Plain text without markdown.
- Wrapped to the screen width (`width`).
- Transliterated to Latin letters when the screen can't show anything else (`ascii`).
- Cut to a length (`limit`).

The model is told that the question comes from a small device, so it answers briefly.

**Safety.** Devices get read-only answers by default: questions, status, files. They can't run commands. If you
turn on *Let devices run actions* in `/devices`, every action still asks first: on the device itself
(`ALLOW? … (y/a/n)`) over serial and TCP, and in the web UI or Discord for the other links. Each device keeps its
own short conversation, apart from your chat.

---

## HTTP: ESP32, ESP8266, anything with Wi-Fi
`/devices` → *Show the device key and examples* prints the key.

```
GET http://<deck>:8765/ask?k=<key>&q=<question>&w=16&a=1&n=200
```
- `w`: screen width
- `a=1`: Latin letters only
- `n`: maximum characters

The answer comes back as plain text. You can also `POST` the question as the body, with the key in
`X-Liagent-Key`.

```cpp
// ESP32 (Arduino core): ask and print the answer
#include <WiFi.h>
#include <HTTPClient.h>

String ask(const String& q) {
  HTTPClient http;
  String url = "http://192.168.1.20:8765/ask?k=YOUR_KEY&w=16&a=1&q=";
  for (char c : q) { if (isalnum(c)) url += c; else { char b[4]; sprintf(b, "%%%02X", (uint8_t)c); url += b; } }
  http.begin(url);
  http.setTimeout(120000);              // the model may take a while
  String answer = http.GET() == 200 ? http.getString() : "error";
  http.end();
  return answer;
}

void setup() {
  Serial.begin(115200);
  WiFi.begin("ssid", "password");
  while (WiFi.status() != WL_CONNECTED) delay(200);
  Serial.println(ask("2+2*3?"));
}
void loop() {}
```

## Serial: calculators, Arduino, Bluetooth, Meshtastic
**Protocol.** Send one question per line. The deck answers in lines and ends with a line holding just `.`
(set another marker or none in `/devices`). Send `stop` to stop an answer. If actions are allowed, the deck may
send `ALLOW? <what> (y/a/n)`; answer with one letter.

**Wiring to the Pi's UART**
- Connect GPIO14 (TX, pin 8) to the device's RX, GPIO15 (RX, pin 10) to its TX, and GND to GND.
- In `sudo raspi-config` → Interface → Serial: turn the login shell off and the hardware port on. The port is
  then `/dev/serial0`.
- **The Pi is 3.3 V.** A 5 V Arduino's TX needs a voltage divider (1 kΩ + 2 kΩ) before the Pi's RX.

A USB cable is simpler: the device shows up as `/dev/ttyUSB0` or `/dev/ttyACM0`.

**Calculators.** Most graphing calculators have no plain serial port. The usual mod puts a microcontroller
between the two: an Arduino on the TI link port, or an ESP32 inside the case. That board talks to the calculator
on one side and sends text lines to the deck over USB serial (or over HTTP, above) on the other. Set the width
to the calculator's screen: 16 characters on a TI-83/84, about 21 on a Casio fx-9860.

```cpp
// Arduino: type on Serial (or read a keypad), show the answer on a 16x2 I2C LCD
#include <LiquidCrystal_I2C.h>
LiquidCrystal_I2C lcd(0x27, 16, 2);

void setup() { Serial.begin(9600); lcd.init(); lcd.backlight(); }

void loop() {
  static String q;
  // your input here: a keypad, buttons, or the calculator link
  if (q.length()) { Serial.println(q); q = ""; lcd.clear(); }
  while (Serial.available()) {
    String line = Serial.readStringUntil('\n'); line.trim();
    if (line == ".") break;                       // end of the answer
    lcd.clear(); lcd.print(line.substring(0, 16));
    lcd.setCursor(0, 1); lcd.print(line.substring(16, 32));
    delay(1500);                                  // scroll line by line
  }
}
```
Choose *width 16*, *Latin letters only* and baud 9600 in `/devices`.

**Bluetooth (phone or gadget with Bluetooth serial).** Pair the device first, then run
`sudo rfcomm watch hci0` on the deck. `/dev/rfcomm0` appears; add it in `/devices`. On Android, an app such as
*Serial Bluetooth Terminal* is enough to chat.

**Meshtastic.** On the node, enable the *Serial* module in *TEXTMSG* mode, then connect the node to the deck
over USB or UART. Add it as a serial device at the baud you set in the module. Messages from the mesh channel
reach the deck, and the answers go back to the channel. The channel's key (PSK) decides who can ask.

## LoRa: RYLR998 / RYLR896 (km, no internet)
**On the deck**
- Wiring: module VDD to 3.3 V, TXD to the Pi's RX, RXD to the Pi's TX, GND to GND.
- In `/devices`: *LoRa module*, baud **115200**.
- Set the allowed addresses and a PIN. Radio is open to anyone in range.

**On both modules (once, over serial)**
```
AT+NETWORKID=5      same on both
AT+ADDRESS=1        deck = 1, pocket device = 2
AT+BAND=868000000   868 MHz in Europe/Russia, 915000000 in the Americas
```

**Asking from the pocket device**
```
AT+SEND=1,15,1234 how hot?
```
Here `1` is the deck's address, `15` is the message length in bytes, and `1234` is the PIN. The answer arrives
as `+RCV=1,…,<text>,…`, in parts of up to 200 characters.

Range depends on antennas and terrain: roughly 1–5 km between buildings, much more in line of sight.

## SMS: GSM modem (SIM800L, SIM7600, USB LTE stick)
- **Power.** A SIM800L needs 3.7–4.2 V with 2 A peaks: a LiPo cell or a buck converter. The Pi's 3.3 V pin
  can't supply that.
- **Wiring.** TX/RX/GND to the Pi's UART (as above), or USB for an LTE stick.
- **Setup.** In `/devices` choose *GSM modem*, baud 115200 (SIM800 also auto-detects 9600). List the phone
  numbers allowed to ask; other numbers are ignored.

Answers are SMS in Latin letters, up to 3 messages. Your operator's SMS prices apply.

## TCP
```
$ nc 192.168.1.20 8767
liagent: send the device key
<key>
ok, ask away
what's the CPU temperature?
48 C, normal.
.
```

## MQTT
In `/devices` choose *MQTT broker*: `mqtt://user:pass@host:1883`, or `mqtts://…` for TLS. Pick an unguessable
topic, because anyone who can publish to it can ask.

```
mosquitto_sub -h host -t 'liagent/ab12cd/answer' &
mosquitto_pub -h host -t 'liagent/ab12cd/ask' -m 'is the garage door sensor online?'
mosquitto_pub -h host -t 'liagent/ab12cd/ask' -m '{"q": "temp?", "width": 16, "ascii": true, "reply_to": "lcd/1"}'
```
