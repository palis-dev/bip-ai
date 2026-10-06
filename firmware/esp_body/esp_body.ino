/*
  bip-body — firmware do corpo do Bip (ESP8266 ou ESP32 + PCA9685, 16 servos).

  Fala o mesmo protocolo que o emulador do simulador (brain/body/protocol.py): JSON, uma mensagem por linha,
  por Serial (115200) e por TCP (porta 8266, Wi‑Fi). O cérebro manda posturas/gestos/fala/olhar; o firmware
  só interpola com easing, soma as camadas e respeita a velocidade máxima de cada servo. Telemetria a 5 Hz.

  Comandos:  {"cmd":"pose"|"base","joints":{"head_yaw":20},"ms":400,"ease":"inout"}
             {"cmd":"seq","name":"acenar","keys":[{"t":0,"joints":{...}},...],"loop":0,"scale":1.0,"release_ms":450}
             {"cmd":"talk","on":true,"level":0.6}   {"cmd":"idle","on":true,"energy":0.5}
             {"cmd":"look","yaw":-15,"pitch":5,"ms":300}   {"cmd":"stop"}   {"cmd":"home","ms":800}   {"cmd":"ping"}
  Respostas: {"ok":true,"cmd":"pose"} · eventos {"ev":"hello"...}, {"ev":"pose","joints":{...}}, {"ev":"seq_done","name":"acenar"}

  Bibliotecas (Library Manager): ArduinoJson 7, Adafruit PWM Servo Driver.
  Ajuste WIFI_SSID/WIFI_PASS e, se precisar, os pulsos min/max de cada servo em SERVO_US.
*/

#include <Arduino.h>
#include <ArduinoJson.h>
#include <Wire.h>
#include <Adafruit_PWMServoDriver.h>
#if defined(ESP32)
  #include <WiFi.h>
#else
  #include <ESP8266WiFi.h>
#endif

// ------------------------------------------------------------------ configuração
const char* WIFI_SSID = "SUA-REDE";
const char* WIFI_PASS = "SUA-SENHA";
const uint16_t TCP_PORT = 8266;
const uint32_t LOOP_HZ = 50;
const uint32_t TELEMETRY_MS = 200;

// 16 juntas na ordem dos canais do PCA9685 (igual a brain/body/protocol.py)
const char* JOINT_NAMES[16] = {"head_yaw","head_pitch","head_roll","torso_yaw","torso_pitch","l_shoulder","l_shoulder_fwd","l_elbow",
                               "r_shoulder","r_shoulder_fwd","r_elbow","l_hip","l_knee","r_hip","r_knee","ears"};
const float JOINT_LO[16]   = {-60,-30,-25,-30,-15,-20,-30,  0,-20,-30,  0,-20, 0,-20, 0,-30};
const float JOINT_HI[16]   = { 60, 30, 25, 30, 25,170,120,135,170,120,135, 45,70, 45,70, 30};
const float JOINT_VMAX[16] = {240,200,200,120,100,300,300,360,300,300,360,160,220,160,220,400};  // graus/s
const float NEUTRAL[16]    = {0,0,0,0,2,8,0,12,8,0,12,0,0,0,0,0};
// pulso (µs) do servo em JOINT_LO e em JOINT_HI — calibre no seu robô
const uint16_t SERVO_US[16][2] = {{900,2100},{1100,1900},{1150,1850},{1100,1900},{1200,1700},{600,2400},{900,2200},{1000,2200},
                                  {600,2400},{900,2200},{1000,2200},{1100,1900},{1200,2000},{1100,1900},{1200,2000},{1100,1900}};

Adafruit_PWMServoDriver pwm = Adafruit_PWMServoDriver(0x40);
WiFiServer server(TCP_PORT);
WiFiClient client;

// ------------------------------------------------------------------ estado
struct Tween { float start, target; uint32_t t0, ms; char ease; };   // ease: l,i,o,n(inout)
Tween baseT[16];
Tween lookT[2];   // head_yaw, head_pitch (offset)
bool lookOn[2] = {false, false};
float out[16];

struct Key { uint32_t t; float v[16]; bool has[16]; };
const int MAX_KEYS = 12;
struct Seq { bool active=false; char name[24]; Key keys[MAX_KEYS]; int n=0; int loop=0; float scale=1; uint32_t t0, release=400; float startV[16]; } seq;

bool talkOn=false; float talkLevel=0, lvl=0; uint32_t talkT0=0;
bool idleOn=true; float energy=0.5;
uint32_t lastLoop=0, lastTel=0;
String serialBuf, tcpBuf;

float easeF(char k, float x){ x = constrain(x,0,1); if(k=='l') return x; if(k=='i') return x*x; if(k=='o') return 1-(1-x)*(1-x); return 0.5f-0.5f*cosf(PI*x); }
float tweenV(const Tween& t, uint32_t now){ if(t.ms==0) return t.target; float x=(float)(now-t.t0)/t.ms; return t.start+(t.target-t.start)*easeF(t.ease,x); }
char easeOf(const char* s){ if(!s) return 'n'; if(!strcmp(s,"linear")) return 'l'; if(!strcmp(s,"in")) return 'i'; if(!strcmp(s,"out")) return 'o'; return 'n'; }
int jointIndex(const char* n){ for(int i=0;i<16;i++) if(!strcmp(JOINT_NAMES[i],n)) return i; return -1; }
float clampJ(int i, float v){ return constrain(v, JOINT_LO[i], JOINT_HI[i]); }

void writeServo(int i, float deg){
  float f = (deg - JOINT_LO[i]) / (JOINT_HI[i]-JOINT_LO[i]);
  uint16_t us = SERVO_US[i][0] + (uint16_t)(f*(SERVO_US[i][1]-SERVO_US[i][0]));
  pwm.writeMicroseconds(i, us);
}

// ------------------------------------------------------------------ saída
void sendLine(const JsonDocument& doc){ String s; serializeJson(doc, s); Serial.println(s); if(client && client.connected()) client.println(s); }
void ok(const char* cmd){ JsonDocument d; d["ok"]=true; d["cmd"]=cmd; sendLine(d); }

// ------------------------------------------------------------------ camadas
float seqValue(int j, float base, uint32_t now, bool& alive){
  if(!seq.active) return base;
  uint32_t el = now - seq.t0; uint32_t period = seq.keys[seq.n-1].t; uint32_t activeMs = period*(seq.loop+1);
  if(el >= activeMs + seq.release){ return base; }
  // último valor da junta nos keyframes
  auto keyValue = [&](uint32_t t, bool& has)->float{
    int prev=-1; float prevV=0; uint32_t prevT=0;
    for(int k=0;k<seq.n;k++){ if(!seq.keys[k].has[j]) continue;
      if(seq.keys[k].t >= t){
        if(prev<0){ float x = seq.keys[k].t? (float)t/seq.keys[k].t : 1; has=true; return seq.startV[j] + (seq.keys[k].v[j]-seq.startV[j])*easeF('n',x); }
        float span = max(1.0f,(float)(seq.keys[k].t-prevT)); float x=(t-prevT)/span; has=true; return prevV + (seq.keys[k].v[j]-prevV)*easeF('n',x); }
      prev=k; prevV=seq.keys[k].v[j]; prevT=seq.keys[k].t; }
    if(prev>=0){ has=true; return prevV; } has=false; return base; };
  bool has=false;
  if(el >= activeMs){ float last = keyValue(period, has); if(!has) return base; float tgt = base + (last-base)*seq.scale; float x=(float)(el-activeMs)/max(1u,seq.release); alive=true; return tgt + (base-tgt)*easeF('n',x); }
  uint32_t t = period? el % period : 0; float v = keyValue(t, has); if(!has) return base; alive=true; return base + (v-base)*seq.scale;
}

void step(uint32_t now){
  float dt = (now - lastLoop)/1000.0f; if(dt<=0) dt = 1.0f/LOOP_HZ; if(dt>0.1f) dt=0.1f; lastLoop=now;
  float tl = talkOn? talkLevel : 0; lvl += (tl-lvl)*(tl>lvl? 0.45f:0.12f);
  float tsec = now/1000.0f, tt = (now-talkT0)/1000.0f;
  float breath = sinf(2*PI*0.22f*tsec); float e = 0.5f+energy;
  bool alive=false;
  for(int j=0;j<16;j++){
    float base = tweenV(baseT[j], now); float target = seqValue(j, base, now, alive);
    if(j==0 && lookOn[0]) target += tweenV(lookT[0], now); if(j==1 && lookOn[1]) target += tweenV(lookT[1], now);
    if(idleOn){ if(j==4) target += 1.3f*breath; if(j==5||j==8) target += 1.4f*breath; if(j==1) target += 0.9f*breath + 1.6f*e*sinf(2*PI*0.07f*tsec);
                if(j==0) target += 3.5f*e*(0.6f*sinf(2*PI*0.05f*tsec)+0.4f*sinf(2*PI*0.13f*tsec+1.3f)); if(j==2) target += 1.2f*e*sinf(2*PI*0.04f*tsec); }
    if(lvl>0.02f){ float a=1.5f+5.0f*lvl; float beat=max(0.0f,sinf(2*PI*2.3f*tt)), beat2=max(0.0f,sinf(2*PI*2.3f*tt+PI));
                   if(j==1) target += a*(0.7f*sinf(2*PI*2.3f*tt)+0.3f*sinf(2*PI*0.9f*tt+0.7f)); if(j==0) target += (1.0f+2.5f*lvl)*sinf(2*PI*1.3f*tt+2.1f);
                   if(j==5) target += (3+9*lvl)*beat; if(j==8) target += (3+9*lvl)*beat2; if(j==7) target += (4+10*lvl)*beat; if(j==10) target += (4+10*lvl)*beat2;
                   if(j==15) target += 7*lvl*sinf(2*PI*4.1f*tt); if(j==4) target += 1.5f*lvl*sinf(2*PI*1.15f*tt); }
    target = clampJ(j, target);
    float stepMax = JOINT_VMAX[j]*dt; float d = constrain(target-out[j], -stepMax, stepMax);
    out[j] += d*min(1.0f, 0.35f+dt*14.0f);
    writeServo(j, out[j]);
  }
  if(seq.active && !alive && (now-seq.t0) >= seq.keys[seq.n-1].t*(seq.loop+1)+seq.release){ seq.active=false; JsonDocument d; d["ev"]="seq_done"; d["name"]=seq.name; sendLine(d); }
}

// ------------------------------------------------------------------ comandos
void handle(JsonDocument& doc, uint32_t now){
  const char* cmd = doc["cmd"] | "";
  if(!strcmp(cmd,"pose") || !strcmp(cmd,"base")){
    uint32_t ms = doc["ms"] | 400; char ez = easeOf(doc["ease"]);
    for(JsonPair kv : doc["joints"].as<JsonObject>()){ int j=jointIndex(kv.key().c_str()); if(j<0) continue; baseT[j] = {tweenV(baseT[j],now), clampJ(j, kv.value().as<float>()), now, ms, ez}; }
    ok(cmd); return; }
  if(!strcmp(cmd,"seq")){
    JsonArray keys = doc["keys"].as<JsonArray>(); if(keys.isNull() || keys.size()==0){ JsonDocument d; d["ok"]=false; d["cmd"]="seq"; d["error"]="sem keyframes"; sendLine(d); return; }
    seq.n=0; strlcpy(seq.name, doc["name"] | "gesto", sizeof(seq.name)); seq.loop = doc["loop"] | 0; seq.scale = doc["scale"] | 1.0f; seq.release = doc["release_ms"] | 400; seq.t0=now;
    for(int j=0;j<16;j++) seq.startV[j]=out[j];
    for(JsonObject k : keys){ if(seq.n>=MAX_KEYS) break; Key& K = seq.keys[seq.n++]; K.t = k["t"] | 0; for(int j=0;j<16;j++) K.has[j]=false;
      for(JsonPair kv : k["joints"].as<JsonObject>()){ int j=jointIndex(kv.key().c_str()); if(j<0) continue; K.v[j]=clampJ(j, kv.value().as<float>()); K.has[j]=true; } }
    seq.active=true; ok("seq"); return; }
  if(!strcmp(cmd,"look")){ uint32_t ms = doc["ms"] | 300;
    if(!doc["yaw"].isNull()){ float cur = lookOn[0]? tweenV(lookT[0],now):0; lookT[0]={cur,(float)doc["yaw"],now,ms,'o'}; lookOn[0]=true; }
    if(!doc["pitch"].isNull()){ float cur = lookOn[1]? tweenV(lookT[1],now):0; lookT[1]={cur,(float)doc["pitch"],now,ms,'o'}; lookOn[1]=true; }
    ok("look"); return; }
  if(!strcmp(cmd,"talk")){ bool on = doc["on"] | true; if(on && !talkOn) talkT0=now; talkOn=on; talkLevel = on? constrain((float)(doc["level"] | 0.5f),0,1) : 0; ok("talk"); return; }
  if(!strcmp(cmd,"idle")){ idleOn = doc["on"] | true; if(!doc["energy"].isNull()) energy = constrain((float)doc["energy"],0,1); ok("idle"); return; }
  if(!strcmp(cmd,"stop")){ seq.active=false; talkOn=false; talkLevel=0; lookOn[0]=lookOn[1]=false; for(int j=0;j<16;j++) baseT[j]={out[j],out[j],now,0,'n'}; ok("stop"); return; }
  if(!strcmp(cmd,"home")){ uint32_t ms = doc["ms"] | 800; seq.active=false; talkOn=false; talkLevel=0; lookOn[0]=lookOn[1]=false; for(int j=0;j<16;j++) baseT[j]={tweenV(baseT[j],now),NEUTRAL[j],now,ms,'n'}; ok("home"); return; }
  if(!strcmp(cmd,"ping")){ JsonDocument d; d["ok"]=true; d["cmd"]="ping"; d["fw"]="bip-body/0.1"; d["t"]=now; sendLine(d); return; }
  JsonDocument d; d["ok"]=false; d["cmd"]=cmd; d["error"]="comando desconhecido"; sendLine(d);
}

void feed(String& buf, char c, uint32_t now){
  if(c=='\n'){ buf.trim(); if(buf.length()){ JsonDocument doc; if(deserializeJson(doc, buf)==DeserializationError::Ok) handle(doc, now); } buf=""; }
  else if(buf.length() < 1500) buf += c;
}

// ------------------------------------------------------------------ arduino
void setup(){
  Serial.begin(115200);
  Wire.begin(); pwm.begin(); pwm.setPWMFreq(50);
  uint32_t now = millis();
  for(int j=0;j<16;j++){ out[j]=NEUTRAL[j]; baseT[j]={NEUTRAL[j],NEUTRAL[j],now,0,'n'}; writeServo(j,out[j]); }
  WiFi.mode(WIFI_STA); WiFi.begin(WIFI_SSID, WIFI_PASS);
  for(int i=0;i<40 && WiFi.status()!=WL_CONNECTED;i++) delay(250);
  if(WiFi.status()==WL_CONNECTED) server.begin();
  JsonDocument d; d["ev"]="hello"; d["fw"]="bip-body/0.1"; d["servos"]=16; d["ip"]= WiFi.status()==WL_CONNECTED ? WiFi.localIP().toString() : "sem wifi"; sendLine(d);
  lastLoop = now;
}

void loop(){
  uint32_t now = millis();
  if(!client || !client.connected()){ WiFiClient c = server.available(); if(c){ client = c; JsonDocument d; d["ev"]="hello"; d["fw"]="bip-body/0.1"; d["servos"]=16; sendLine(d);} }
  while(Serial.available()) feed(serialBuf, (char)Serial.read(), now);
  while(client && client.connected() && client.available()) feed(tcpBuf, (char)client.read(), now);
  if(now - lastLoop >= 1000/LOOP_HZ) step(now);
  if(now - lastTel >= TELEMETRY_MS){ lastTel = now; JsonDocument d; d["ev"]="pose"; d["t"]=now; JsonObject j = d["joints"].to<JsonObject>(); for(int i=0;i<16;i++) j[JOINT_NAMES[i]] = roundf(out[i]*10)/10; sendLine(d); }
}
