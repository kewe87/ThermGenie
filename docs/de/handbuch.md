# ThermGenie Handbuch

**Deutsch** · [English](../en/manual.md) · [Zurück zur Übersicht](../../README.md)

Dieses Handbuch beschreibt alle Funktionen von ThermGenie: was sie tun, wann sie auslösen, was sie brauchen und womit sie
sich einstellen lassen. Für einen ersten Überblick genügt die [README](../../README.md).

## Inhalt

1. [Grundprinzip](#1-grundprinzip)
2. [Einrichtung](#2-einrichtung)
3. [Bedienung](#3-bedienung)
4. [Regelung](#4-regelung)
5. [Automatiken im Alltag](#5-automatiken-im-alltag)
6. [Automatiken für Luft und Sommer](#6-automatiken-für-luft-und-sommer)
7. [Schutz und Überwachung](#7-schutz-und-überwachung)
8. [Entitäten und Dienste](#8-entitäten-und-dienste)
9. [Meldungen](#9-meldungen)
10. [Fehlersuche](#10-fehlersuche)
11. [Wie die Daten aktuell bleiben](#11-wie-die-daten-aktuell-bleiben)
12. [Beispiele und Anwendungsfälle](#12-beispiele-und-anwendungsfälle)
13. [Bekannte Grenzen](#13-bekannte-grenzen)
14. [Entfernen](#14-entfernen)

## 1. Grundprinzip

Ein ThermGenie-Thermostat steht für einen Raum. Es besitzt einen **Raumfühler** und führt bis zu sechs **Heizgeräte** sowie
ein **Klimagerät**. Alle sind vorhandene `climate`-Entitäten aus Home Assistant.

ThermGenie misst nicht selbst und schaltet kein Ventil direkt. Es vergleicht den Raumfühler mit dem Sollwert und gibt jedem
Gerät einen verschobenen Sollwert. Das Gerät regelt dann mit seiner eigenen Technik weiter. Ist es im Raum zu kalt, erhält
das Gerät einen höheren Wert, ist es zu warm, einen niedrigeren.

Drei Regeln gelten immer:

- **Eine Betriebsart zur selben Zeit.** Heizen und Kühlen laufen nie gleichzeitig. Einen automatischen Wechsel zwischen beiden
  gibt es nicht, mit Ausnahme des [Hitzeschutzes](#hitzeschutz).
- **Eine Funktion ist aus, solange ihre Entität fehlt.** Sie müssen nichts abschalten, was Sie nicht eingerichtet haben.
- **Fällt etwas aus, läuft der Rest weiter.** Siehe [Ausfälle](#ausfälle).

## 2. Einrichtung

### Neues Thermostat anlegen

Unter *Einstellungen → Geräte & Dienste → Integration hinzufügen → ThermGenie* führt ein Assistent durch diese Schritte:

| Schritt | Inhalt |
| --- | --- |
| Neues Thermostat | Name, Raumfühler, Luftfeuchte, Heizgeräte, Klimaanlage, Fensterkontakt |
| Versatz und Bremse | Je Heizgerät, siehe [Mehrere Heizgeräte](#mehrere-heizgeräte) |
| Warme Tage | Außenfühler und Grenzwerte |
| Temperaturen | Werte der Profile |
| Alltag und Meldungen | Dienste und Entitäten der Automatiken |

Erforderlich sind nur der Raumfühler und mindestens ein Gerät. Alles andere lässt sich später ergänzen.

### Raumfühler wählen

Wählen Sie den Fühler dort, wo die Temperatur zählt, also im Aufenthaltsbereich. Er sollte nicht in der Sonne, über dem
Heizkörper oder in der Zugluft stehen. Er sollte zudem regelmäßig senden: Bleibt er länger aus als *Raumfühler gilt als
ausgefallen nach* (Standard 120 Minuten), gilt er als ausgefallen. Viele Funkfühler senden nur bei Änderungen. Liegt der
Feuchtefühler am selben Gerät, zählt deshalb auch seine Meldung als Lebenszeichen. Das Popup zeigt das Alter der letzten Meldung.

### Einstellungen ändern

Es gibt zwei Orte:

| Ort | Was dort liegt | Wirkung |
| --- | --- | --- |
| **Geräteseite** des Thermostats | Temperaturen, Grenzwerte, Zeiten, Automatiken, Reglerwerte | Sofort, der Regler behält seinen Zustand |
| **Konfigurieren** in der Integration | Zuordnung der Entitäten, Heizsperre, Frostgrenzen, alle Werte zusätzlich | Mit *Speichern und schließen*, das Thermostat startet dabei neu |

Einige Werte sind auf der Geräteseite zunächst deaktiviert, etwa kp und ki. Sie lassen sich dort einzeln aktivieren.
In einem Raum mit Heizsperre sind Heizwerte ausgeblendet, weil sie dort nichts bewirken.

### Geräte eines Raums tauschen

Ein neuer Raumfühler, ein getauschtes Heizkörperthermostat oder ein anderer Fensterkontakt brauchen kein neues
Thermostat. Unter *Einstellungen → Geräte & Dienste → ThermGenie* öffnen Sie am Eintrag des Raums das Menü (⋮) und
wählen *Neu konfigurieren*. Dort stehen Raumfühler, Luftfeuchte, Heizgeräte, Klimaanlage und Fensterkontakt, bei
mehreren Heizgeräten folgt die Seite mit Versatz und Bremse. Nach dem Speichern startet das Thermostat neu. Es behält
seinen Namen, seine Entitäten, den Verlauf und alles Gelernte. Dieselbe Seite gibt es weiterhin unter *Konfigurieren →
Raum und Geräte*. Wird ein Heizgerät aus dem Raum genommen, gehen sein Ventilsensor und seine Ventilöffnung der
Direktsteuerung mit.

### Einrichtung mit KI

Ist ein KI-Dienst (`ai_task`) eingerichtet, bietet das Menü *Per KI einrichten*. Die KI schlägt Geräte, Fühler und
Temperaturen vor, Sie prüfen diese, und erst das Speichern übernimmt sie. An den Anbieter gehen Namen, Bereiche und Arten der
infrage kommenden Entitäten sowie die aktuellen Einstellungen des Thermostats, jedoch keine Messwerte oder Zustände.

## 3. Bedienung

### Karte

```yaml
type: custom:thermgenie-card
entity: climate.wohnzimmer
```

Die Karte zeigt Status, Raumtemperatur und Sollwert. Ein Tipp öffnet das Bedienfeld. Sie erscheint automatisch in der
Kartenauswahl. Gesperrte Räume zeigen keinen Sollwert.

### Bedienfeld

**Bedienung** enthält Drehregler, Betriebsart und Profile. **Details** enthält:

- **Automatik:** Alle eingerichteten Automatiken. Ein Tipp schaltet eine Automatik für dieses Thermostat ein oder aus.
- **Raumklima:** Luftfeuchte und Taupunkt. Regelt der Raum nach Humidex oder gefühlter Temperatur, steht dieser Wert dabei.
- **Geräte:** Stellwert und Zustand jedes Geräts.
- **Letzte 24 Stunden:** Raumtemperatur, Sollwert und Laufzeiten.
- **Gerät und Einstellungen:** Führt Administratoren zur Geräteseite.

### Betriebsarten

| Betriebsart | Verhalten |
| --- | --- |
| **Aus** | Alle Geräte werden ausgeschaltet. Geräte ohne Aus-Modus gehen auf ihren niedrigsten Sollwert. |
| **Heizen** | Die gewählte [Heizquelle](#heizquelle) arbeitet, die übrigen Geräte sind aus. |
| **Kühlen** | Das Klimagerät arbeitet, die Heizgeräte sind aus. |
| **Trocknen, Lüfter** | Sofern das Klimagerät sie anbietet. Es arbeitet dann nach eigener Logik, ohne Eingriff des Reglers. |

Ein Klimagerät, das ThermGenie nicht gestartet hat, wird im nächsten Regeltakt wieder ausgeschaltet, wenn es gerade nicht
arbeiten soll.

### Profile

Heizen und Kühlen haben getrennte Werte. Das Thermostat merkt sich beide.

| Profil | Heizen, Standard | Kühlen, Standard |
| --- | --- | --- |
| Frostschutz | 7 °C | |
| Eco | 19 °C | 26 °C |
| Komfort | 21 °C | 24 °C |
| Boost | 23 °C | 22 °C |

Ändern Sie den Sollwert von Hand, ist kein Profil mehr aktiv. Ändern Sie den Wert eines Profils, folgt ein Thermostat, das
gerade in diesem Profil steht, sofort.

## 4. Regelung

### So entsteht der Stellwert

In jedem Regeltakt (Standard 5 Minuten) rechnet ThermGenie für jedes Gerät:

```
Stellwert = Sollwert + Versatz + P-Anteil + I-Anteil − Bremse
```

| Teil | Bedeutung | Einstellung, Standard |
| --- | --- | --- |
| **P-Anteil** | Abweichung mal Faktor. Reagiert sofort, gleicht aber nicht alles aus. | P-Anteil, 0,3 |
| **I-Anteil** | Summiert die Abweichung über die Zeit und gleicht so den Rest aus. Hinter dem Ziel halbiert sich die Summe je Takt. | I-Anteil, 0,05, Grenze 20 |
| **Bremse** | Nimmt kurz vor dem Ziel Leistung weg, abhängig vom Temperaturanstieg der letzten 30 Minuten. Wirkt erst innerhalb von 1 K vor dem Ziel. | D-Anteil, 0, also aus |
| **Begrenzung** | Die Korrektur aus den drei Teilen bleibt innerhalb dieser Grenze. | Größte Sollwert-Verschiebung, 2 K |

Das Ergebnis wird auf die Schrittweite gerundet und auf den Bereich des Geräts begrenzt. Ein neuer Befehl geht nur hinaus,
wenn sich der Wert um mindestens *Kleinster Schritt je Funkbefehl* (Standard 0,5 K) ändert. Das schont Funkkanal und
Batterien. Nach einer Bedienung werden die Geräte sofort angeglichen.

**Zwei Ausnahmen für Heizkörper,** weil Thermostatventile träge schließen:

- **Raum deutlich zu warm:** Ab 0,2 K über dem Sollwert erhält der Heizkörper seinen niedrigsten Sollwert, statt langsam herunterzuzählen. Solange er zu ist, sammelt der I-Anteil kein weiteres Minus an, damit das nächste Heizen nicht verzögert startet. Sobald der Raum wieder beim Sollwert ist, regelt er normal weiter. Die Grenzen gelten auch mit *Sollwert auf den Gerätefühler umrechnen*.
- **Niedrigerer Sollwert:** Der aufgesammelte I-Anteil wird sofort gelöscht, damit er das neue Ziel nicht überheizt.

Fürs Kühlen gibt es einen eigenen Satz dieser Werte. Die Standardwerte passen für die meisten Räume. Ändern Sie nur in kleinen
Schritten und beobachten Sie danach einige Tage.

### Regeln nach

Mit einem Feuchtefühler berechnet ThermGenie drei Werte. Getrennt für Heizen und Kühlen wählen Sie, nach welchem geregelt wird:

| Auswahl | Rechnung | Geeignet für |
| --- | --- | --- |
| **Echte Temperatur** | Der Wert des Raumfühlers | Heizen, Standard |
| **Humidex** | Kanadische Standardformel. Die Feuchte zählt immer und ohne Grenze, der Wert liegt oft einige Grad über der Temperatur. | Kühlen im Hochsommer |
| **Gefühlte Temperatur** | Temperatur plus 0,5 K je Grad Taupunkt über 16 °C, höchstens 2,5 K | Kühlen und Nacht, auch für Innenräume mit normaler Luft |

Die Raumtemperatur in Karte und Bedienfeld zeigt immer den gewählten Wert. Der Sollwert bezieht sich ebenfalls darauf. Bei
Humidex entspricht ein Sollwert von 26 also nicht 26 °C Lufttemperatur. Stellen Sie den Sollwert entsprechend ein. Ohne
Feuchtefühler gilt immer die echte Temperatur.

### Heizquelle

Hat ein Thermostat Heizgeräte **und** ein Klimagerät, legt *Heizen mit* fest, was in der Betriebsart Heizen arbeitet:

| Auswahl | Verhalten |
| --- | --- |
| **Nur Heizkörper** | Standard. Das Klimagerät bleibt aus. |
| **Nur Klimaanlage** | Das Klimagerät heizt, die Heizkörper bleiben aus. |
| **Heizkörper und Klimaanlage** | Beide arbeiten auf denselben Sollwert. |

Die Umstellung wirkt sofort. Es gelten folgende Besonderheiten:

- Bietet das Klimagerät keinen Heizmodus an oder ist es nicht erreichbar, übernehmen die Heizkörper.
- Das Klimagerät nutzt auch beim Heizen die Reglerwerte aus dem Abschnitt Kühlen.
- Bei offenem Fenster geht das Klimagerät aus, Heizkörper gehen auf Frostschutz.
- Thermostate ohne Heizkörper bieten Heizen nicht an, auch wenn das Klimagerät es könnte.

### Mehrere Heizgeräte

Sie können ein Thermostat mehrere Heizkörper führen lassen, auch über mehrere verbundene Räume.

- **Versatz:** Verschiebt den Sollwert dieses Heizkörpers, zum Beispiel −0,5 K für einen, der näher am Raumfühler steht.
- **Bremse:** Ein großer Heizkörper heizt lange nach und braucht eine stärkere Bremse als ein kleiner.

Jeder Heizkörper hat seinen eigenen Regler. Der Ausfall eines Heizkörpers beeinträchtigt die anderen nicht.

### Gerätefühler berücksichtigen

*Sollwert auf den Gerätefühler umrechnen* ist für Geräte gedacht, deren eigener Fühler deutlich vom Raum abweicht, etwa direkt
am warmen Heizkörper. Der Stellwert wird dann um die Differenz zwischen Gerätefühler und Raumfühler verschoben.

### Lernende Bremse

*Bremse aus dem Überschwingen lernen* passt die Bremse nach jeder sauberen Heizphase an. Sie wirkt nur, wenn die Bremse größer
als 0 eingestellt ist, denn sie verändert deren Wert über einen Faktor.

- Eine Heizphase beginnt mindestens 0,3 K unter dem Ziel und endet, sobald die Temperatur 0,1 K unter ihren Höchstwert fällt.
- Überschwingen über 0,3 K: Faktor mal 1,1. Unter 0,1 K: Faktor mal 0,95. Der Faktor bleibt zwischen 0,25 und 2,5.
- Mit einem *Vorlauffühler* wird getrennt für unter 60 °C, 60 bis 70 °C und über 70 °C gelernt.

### Regelung optimieren

Während die Bremse nur das Anfahren des Ziels betrifft, bewertet diese Funktion die Regelung insgesamt und passt kp und ki an.

| Stufe | Verhalten |
| --- | --- |
| **Manuell** | Standard. Es wird nichts gemessen. |
| **Nur beobachten** | Es wird gemessen und vorgeschlagen, die Regelung bleibt unverändert. |
| **Automatisch** | Kleine Schritte werden selbst ausgeführt. |

**Gemessen** wird jede Heizphase, die mindestens 0,5 K unter dem Ziel beginnt: die Aufheizdauer je Kelvin, danach drei Stunden
lang Überschwingen, Unterschreiten und Pendeln um das Ziel. Erreicht der Raum das Ziel nicht binnen acht Stunden, zählt das als
langsame Phase.

**Nicht gezählt** werden Phasen mit offenem Fenster, Sperre durch warme Tage, ausgefallenem Fühler, geändertem Sollwert oder
einer Verstellung am Gerät. Ändert sich der Sollwert frühestens eine Stunde nach Erreichen des Ziels, zählt das bis dahin
Gemessene noch. Heizt nur die Klimaanlage, wird nicht gemessen.

**Ausgewertet** wird nach fünf Phasen mit dem Median, sodass ein Ausreißer, etwa Sonne auf dem Fühler, nichts bewirkt:

| Befund (Median) | Schritt |
| --- | --- |
| Mindestens 2 Pendelbewegungen | kp mal 0,9, ki mal 0,85 |
| Überschwingen über 0,3 K | ki mal 0,85 |
| Unterschreiten über 0,3 K | ki mal 1,1 |
| Über 3 Stunden je Kelvin und Überschwingen unter 0,1 K | kp mal 1,1 |
| Sonst | Keine Änderung |

Die Faktoren bleiben zwischen 0,5 und 2. Ihre eingestellten Werte bleiben dabei unberührt und bilden die Grundlage. Wird das
Ergebnis nach einem Schritt schlechter, nimmt ThermGenie ihn zurück und versucht ihn für drei Auswertungen nicht erneut.

**Stand ablesen:** Unter Diagnose zeigt *Optimierung* Aus, Misst oder Vorschlag liegt vor. Die Attribute enthalten die Anzahl
der Phasen, die Faktoren, die letzte Messung, den Vorschlag und die letzten Schritte. *Aktuelles kp* und *Aktuelles ki* zeigen,
womit gerade geregelt wird. Vorschläge und Schritte stehen zudem im Logbuch.

**Zurücksetzen:** *Gelerntes vergessen* setzt Bremsfaktoren und Optimierung auf Anfang. Das Protokoll der Phasen bleibt.

**Empfehlung:** Beginnen Sie mit *Nur beobachten*. Bei ein bis zwei Heizphasen am Tag vergehen bis zum ersten Vorschlag etwa
drei bis fünf Tage. Die Optimierung betrifft nur das Heizen über Heizkörper. Thermostatventile mit eigener Regelung reagieren
träge, deshalb sind die Schritte bewusst klein.

### Direktsteuerung der Ventile

Heizkörperthermostate, deren Ventilöffnung sich setzen lässt (zum Beispiel Sonoff TRVZB über Zigbee2MQTT), kann
ThermGenie direkt steuern. Statt eines verschobenen Sollwerts erhält das Ventil eine Öffnung in Prozent. Dafür lernt
ThermGenie laufend ein kleines Wärmemodell des Raums: wie stark die Heizkörper bei welcher Vorlauftemperatur heizen,
wie schnell der Raum nach außen Wärme verliert und wie träge die Heizkörper sind. Mit diesem Modell plant es die
Öffnung zwei Stunden voraus und schließt rechtzeitig, bevor der Raum überschwingt. Liegt der Raum mindestens ein halbes Grad unter dem Ziel,
etwa morgens nach dem Wechsel von Eco auf Komfort, öffnet das Ventil zum Aufheizen ganz (bis zur *Größten Ventilöffnung*) und
nimmt erst zurück, wenn die Wärme, die noch im Heizkörper steckt, den Raum den Rest des Weges trägt. Bis das Modell den Raum kennt,
meist nach zwei bis drei Tagen, regelt ein einfacher Regler die Ventile. Auch er schaut voraus: Steigt der
Raum schnell, bremst er nach dem Stand, den der Raum mit dem Nachheizen der Heizkörper erreichen wird. Eine lange warme Phase, etwa ein warmer Abend, lässt ihn nicht vergessen, dass der Raum
überhaupt Wärme braucht: Er behält die Hälfte eines groben Bedarfs nach der Außentemperatur und heizt deshalb sofort
wieder, wenn der Raum unter das Nachtziel fällt. Das Gelernte bleibt über Neustarts
erhalten, auch was der einfache Regler über die nötige Öffnung herausgefunden hat, und erscheint als Sensor *Ventilöffnung*, samt Kurve der nötigen Öffnung je Außentemperatur.

Das Thermostat behält den Sollwert als Rückfall. Fällt der Raumfühler aus, bekommt es sein Ventil zurück und regelt
selbst, höchstens bis zur *Größten Ventilöffnung*. Eine kurze Lücke des Fühlers, etwa beim Neustart von Zigbee2MQTT, ist
noch kein Ausfall: Bis zu 15 Minuten plant ThermGenie mit dem letzten Wert weiter. Bei offenem Fenster, ausgeschalteter Heizung oder warmem Tag schließt das Ventil. Heizkörper ohne
Ventilsteuerung bleiben im Sollwert-Betrieb, beide Arten lassen sich in einem Raum mischen. Eingerichtet wird es unter
*Einstellungen → Direktsteuerung*, die Ventil-Entitäten werden am Gerät erkannt.

Zum Öffnungsgrad gehört beim TRVZB ein Schließgrad. ThermGenie findet ihn über den Namen: Endet die Entität des
Öffnungsgrads auf `valve_opening_degree`, wird `valve_closing_degree` desselben Geräts mitgesetzt. Trägt der Öffnungsgrad
einen eigenen Namen, wird nur er gesetzt, und der Schließgrad bleibt, wie er am Gerät steht.

Nimmt das Thermostat eine Raumtemperatur von außen an (beim TRVZB *Externe Temperatur*), bekommt es zusätzlich ein
Sicherheitsnetz für den Fall, dass Home Assistant ausfällt: ThermGenie schickt ihm die Raumtemperatur, bei einer
Änderung ab 0,3 °C und sonst einmal pro Stunde, und stellt seinen Sollwert 2 °C über das Ziel. Im Alltag führt
ThermGenie das Ventil, das Thermostat schließt nur, wenn der Raum deutlich zu warm wird. Schweigt Home Assistant,
schließt es dann selbst, und nach zwei Stunden ohne neue Werte regelt es mit seinem eigenen Fühler weiter. Fällt nur
der Raumfühler aus, stellt ThermGenie das Thermostat sofort auf seinen eigenen Fühler um und nach der Rückkehr wieder
zurück. Die seltenen Werte kosten kaum Batterie.

Das Modell rechnet mit fünf möglichen Trägheiten der Heizkörper (10 bis 110 Minuten) und mehreren Ventilkennlinien
nebeneinander und nutzt die Kombination, die den Raum am besten beschreibt. Ein Heizkörperventil ist keine gerade
Linie: Unterhalb einer gewissen Öffnung fließt fast nichts, und lange vor ganz offen bekommt der Heizkörper schon alles.
Eine steile Kennlinie wird nur genommen, wenn sie den Raum klar besser beschreibt als die gerade; passen beide gleich
gut, gewinnt die geradere. Gewechselt wird erst, wenn eine andere Kombination deutlich besser passt, damit die Planung
nicht zwischen fast gleich guten hin und her springt. Wie viel Wärme ein Heizkörper abgibt, hängt außerdem vom Vorlauf
ab: Bei heißem Vorlauf gibt dieselbe Öffnung deutlich mehr als bei kühlem.

Bei einer steilen Kennlinie plant das Modell auch einen kurzen kräftigen Stoß, der später wieder zurückgenommen wird:
Ein großer Heizkörper in einem kleinen Raum braucht zum Aufheizen kurz viel und danach wenig. Da alle paar Minuten neu
geplant wird, nimmt es den Stoß rechtzeitig zurück, bevor die Nachwärme den Raum über das Ziel trägt.

Eine kleine laufende Korrektur gleicht aus, was das Modell nicht weiß. Sie lernt nur in der Nähe des Ziels (innerhalb
von 0,5 K): Ein Sprung des Ziels, etwa morgens, soll sie nicht aufziehen. Sie wird in Wärme gemessen, nicht in
Ventilprozent: Steigt der Vorlauf, öffnet sie entsprechend weniger, fällt er, mehr. Die schnelle Korrektur für einen
kalten Raum, der nicht wärmer wird, greift nicht, solange der Heizkörper noch aufheizt und die schon anrollende Wärme
den Raum ans Ziel bringt.

**Werte im Sensor:** `control` zeigt, wer regelt (`pi` Anlernregler, `model` Modell, `closed` geschlossen,
`device` Thermostat selbst). `heating_power`, `heat_loss` und `delay_min` beschreiben den Raum, `fit_k_per_h` wie genau
das Modell vorhersagt, `curve` die nötige Öffnung je Außentemperatur beim aktuellen Ziel. *Gelerntes vergessen* setzt
auch das Raummodell zurück.

### Thermal Wellbeing: nach Gefühl statt nach Zahl

**Hintergrund.** Ob ein Raum angenehm ist, hängt nur zum Teil an der Lufttemperatur. Luftfeuchte, Zugluft, die
Wärme von Wänden und Fenstern, Kleidung, Bewegung, Tageszeit und die Jahreszeit spielen mit, und jeder Mensch empfindet
anders. Die Komfortforschung beschreibt das seit Langem (etwa Fangers PMV-Modell, ISO 7730), doch ein Thermostat kennt
nur eine Zahl. Die Folge: Man stellt 21 °C ein, findet es trotzdem zu kühl und dreht auf 23 °C, oder man sieht „19 °C“
und friert, bevor man überhaupt nachgespürt hat. Thermal Wellbeing dreht das um. Es fragt nicht nach einer Zahl, sondern
danach, wie es sich anfühlt, und lernt daraus, was in diesem Raum zu welcher Zeit wirklich angenehm ist.

**Umschalten.** Jeder Raum lässt sich zwischen *Thermostat* und *Thermal Wellbeing* umschalten: mit dem Schalter unten
im Popup, mit dem Schalter *Thermal Wellbeing* auf der Geräteseite oder mit der Aktion `thermgenie.set_wellbeing`. Der
Raum springt dabei nicht, er startet dort, wo er gerade ist. In Thermal Wellbeing gibt es keine Gradzahl mehr, weder
auf der Karte noch im Popup noch in der Nachfrage per Push.

**Antworten.** Man sagt nur, wie es sich anfühlt: 🥶 kalt, 🙁 etwas kühl, 😊 passt, 😐 etwas warm, 🥵 zu warm. Das geht
über die Smileys, über Plus und Minus im Popup, über die Knöpfe einer Push-Mitteilung oder mit der Aktion
`thermgenie.feel`. Auch der Drehknopf am Thermostat ist eine Antwort: ein Stück hoch heißt etwas kühl, ein Stück runter
etwas warm, ab 1,5 Grad gedreht kalt oder zu warm. Genauso zählt ein Wert von außen, etwa von Alexa über eine Matter-Bridge: „Alexa, Wohnzimmer wärmer“ ist etwas kühl, „kälter“ etwas warm. Danach stellt ThermGenie den Knopf wieder dorthin, wo der Raum hin
soll. Hat das Thermostat eine Kindersicherung, schaltet ThermGenie sie selbst: im Thermostat-Betrieb und bei Heizsperre
an, in Thermal Wellbeing aus. Eine zweite Antwort innerhalb von zwei Minuten ersetzt die erste, etwa nach einem
Verklicken.

**Lernen.** ThermGenie merkt sich jede Antwort mit Tageszeit, Wochentag, Außentemperatur und Profil. Daraus ergibt sich
für jeden Moment, wie weit das Angenehme vom Profilwert entfernt liegt: Antworten zu ähnlicher Uhrzeit, bei ähnlichem
Wetter und im selben Profil zählen am meisten, alte Antworten verblassen. Was heute gesagt wurde, wirkt sofort und
klingt über einige Stunden ab, so dass ein einzelner fröstelnder Abend nicht die ganze Woche bestimmt. Ohne Rückmeldung
kehrt das Gelernte langsam zum Profilwert zurück. Die Profile Komfort, Eco und so weiter bleiben und lernen jeweils
mit. Auch im Thermostat-Betrieb lernt ThermGenie mit: Wer den Sollwert eines Profils von Hand verstellt, gibt damit eine
leise Rückmeldung zu diesem Profil. Weitere Schritte von Hand, ohne Profil, zählen nicht.

**Nachfragen.** Nach einer Änderung fragt ThermGenie per Push nach, sobald der Raum etwa eine Stunde dort ist, wo die
Antwort ihn hingeschickt hat, und das so lange, bis sich die Antworten zu einer Tageszeit einpendeln. Danach fragt es
dort nicht mehr. Bei offenem Fenster fragt es nicht, und Antworten bei offenem Fenster werden zwar gespeichert, aber
nicht gelernt. Weicht eine Antwort deutlich von dem ab, was für diese Zeit schon gelernt ist, kommt eine zweite Frage:
Ist gerade etwas Besonderes? Bei „zu warm“ und „kalt“ zweifelt ThermGenie schon früher, und auch dann, wenn derselbe
Raum vor kurzem noch ganz anders beantwortet wurde, etwa eine Wärmequelle, von der es nichts weiß. Die Frage kommt dort,
wo geantwortet wurde: Auf der Karte im Dashboard öffnet sich auf genau diesem Bildschirm das Popup mit der Frage, nach
einer Antwort per Push kommt sie per Push, auch im Fokus-Modus, nach dem Drehknopf oder Alexa ohne Bildschirm ebenfalls
per Push. Zur Wahl stehen Besuch, Sport, krank, gerade heimgekommen, ein eigener Grund zum Eintippen oder
„ganz normal“. *Versehen* stellt alles zurück, als wäre nichts passiert: Das Ziel geht dorthin, wo es vorher war, das Thermostat bekommt seinen alten Sollwert, und nichts wird gelernt, gut, wenn man beim Abnehmen eines Deckels oder im Vorbeigehen ans Rad gestoßen ist. Mit einem besonderen Grund zählt die Antwort nicht dauerhaft, bei Besuch und krank nur für heute, und auch alle weiteren Antworten bis zum nächsten Morgen wirken, ohne gelernt zu werden. Im Popup beendet *Wieder normal* das vorher. So lernt
ThermGenie den Alltag und nicht die Ausnahmen.

**Was man sieht.** Statt einer Zahl zeigt die Karte ein Gesicht und eine Tendenz: wird wärmer, hält oder wird kühler,
auch als Sensor *Tendenz*. Das Gesicht der letzten Antwort bleibt stehen, bis der Raum dort angekommen ist oder die
Geräte nichts mehr tun können, etwa wenn ein zu warmer Raum ohne Klimagerät nur auskühlen kann. Spätestens nach zwei
Stunden ohne weitere Antwort ist es wieder neutral: Wer sich nicht mehr meldet, ist zufrieden. Unter *Details* steht in Worten, was bisher gelernt ist: für morgens, mittags, abends und
spätabends, ob es wärmer oder kühler als eingestellt sein soll, wie sicher das schon ist und wo ThermGenie nicht mehr
nachfragt. Darunter stehen die Antworten, die wegen eines besonderen Grunds nicht dauerhaft zählen.

Thermal Wellbeing funktioniert mit jeder Art von Heizkörperthermostat, mit Direktsteuerung der Ventile nur feiner.

## 5. Automatiken im Alltag

Jede Automatik hat einen Schalter *Automatik: …* auf der Geräteseite und einen Eintrag in den Details. Der Dienst
`thermgenie.set_routine` schaltet sie ebenfalls. Der Zustand bleibt über Neustarts erhalten.

### Schlaf und Anwesenheit

| | |
| --- | --- |
| **Zweck** | Absenken, wenn niemand die Wärme braucht |
| **Benötigt** | *Schlafen*. *Anwesenheit* ist optional und wirkt nur zusammen mit *Schlafen*. |
| **Auslöser** | Änderung einer der beiden Entitäten |
| **Verhalten** | Schlaf an oder niemand zu Hause: Profil Eco. Sonst: Profil Komfort. |

Die Automatik wirkt nur auf die Heizwerte und schaltet die Betriebsart nicht um. Ist ein Zustand unbekannt, geschieht nichts.
Ein von Hand gesetzter Sollwert gilt, bis Schlaf oder Anwesenheit wirklich wechseln, und übersteht auch einen Neustart von Home Assistant.

### Aufheizen zum Wecken

| | |
| --- | --- |
| **Zweck** | Warm, wenn der Wecker klingelt |
| **Benötigt** | *Wecker* (`input_datetime`) oder *Ohne Wecker trotzdem aufheizen* |
| **Auslöser** | Weckzeit minus *Vorheizen vor dem Wecker* (Standard 45 Minuten) |
| **Verhalten** | Wechsel auf Komfort, sofern nicht bereits aktiv |

An Morgen ohne Wecker gilt die feste Zeit *Vorheizen ohne Wecker um* (Standard 07:15), wenn Sie dies wünschen. Es zählt,
was zuerst kommt: Ein Wecker, der erst in ein paar Tagen klingelt, etwa der für Montag, der schon am Freitag gestellt
wird, lässt das Wochenende dazwischen bei der festen Zeit.
Mit *Uhrzeit aus Entität* kommt sie aus einer Entität und hat dann Vorrang. Hat der Wecker heute bereits geklingelt, gilt die
feste Zeit erst wieder morgen. Der Sensor *Nächstes Aufheizen* zeigt den Zeitpunkt.

Die Automatik wirkt nur auf die Heizwerte und startet ein ausgeschaltetes Thermostat nicht.

### Heimweg

| | |
| --- | --- |
| **Zweck** | Warm beim Heimkommen |
| **Benötigt** | *Richtung*, *Entfernung*, *Anwesenheit* |
| **Auslöser** | Richtung meldet `towards`, Entfernung unter *Vorheizen unter* (Standard 20 km), Anwesenheit ist `not_home` |
| **Verhalten** | Betriebsart Heizen mit *Zieltemperatur* (Standard 21 °C) |

Geeignet sind die Sensoren der Integration *Proximity*. Die Automatik löst einmal beim Eintritt in diesen Zustand aus, sodass
ein unterwegs geänderter Sollwert bestehen bleibt. **Sie schaltet die Heizung auch ein, wenn das Thermostat aus war.** Bei
Heizsperre löst sie nicht aus.

### Boost

*Boost endet nach* legt fest, wann das Profil Boost auf Komfort zurückfällt. Bei 0 bleibt es, bis Sie es ändern. Details zeigen
die Endzeit an. Sie gilt auch über einen Neustart von Home Assistant hinweg.

### Fenster

| Situation | Heizkörper | Klimagerät |
| --- | --- | --- |
| Fenster offen, nach Verzögerung (Standard 120 s) | Frostschutz-Wert | Aus |
| Fenster zu, nach Verzögerung (Standard 30 s) | Regeln wie zuvor | Regeln wie zuvor |

Kurzes Öffnen löst also nichts aus. Mehrere Kontakte fassen Sie vorab in einer Gruppe zusammen. Ändert ein Kontakt nur
ein Attribut (Signalstärke, Batterie, Gültigkeit des Werts), ohne dass sich das Fenster bewegt, läuft die Verzögerung
weiter und beginnt nicht von vorn.

Ist der Kontakt kurz nicht erreichbar, etwa beim Neustart von Zigbee2MQTT oder Home Assistant, gilt sein letzter Stand
weiter: Ein offenes Fenster bleibt offen. Fehlt er länger als 30 Minuten, zählt das Fenster als geschlossen, damit ein
Kontakt mit leerer Batterie den Raum nicht auskühlen lässt, und die Störung *Fensterkontakt nicht erreichbar* erscheint.

### Warme Tage

| | |
| --- | --- |
| **Zweck** | Nicht heizen, wenn es draußen warm ist |
| **Benötigt** | *Außenfühler* |
| **Verhalten** | Über *Heizung sperren über* (Standard 20 °C) wird Heizen gesperrt, unter *Sperre aufheben unter* (Standard 17 °C) wieder freigegeben. |

Der Wechsel erfolgt erst, wenn der Zustand 30 Minuten besteht. Zwischen beiden Werten bleibt der bisherige Zustand. Die
Betriebsart bleibt auf Heizen, das Thermostat zeigt „Draußen warm“. Kühlen ist davon nicht betroffen.

## 6. Automatiken für Luft und Sommer

### Luft verteilen

| | |
| --- | --- |
| **Zweck** | Warme oder kalte Luft im Raum verteilen |
| **Benötigt** | *Ventilator* (`fan`). *Zweiter Fühler* ist optional. |
| **Auslöser** | Das Thermostat heizt oder kühlt gerade tatsächlich, je nach *Beim Heizen* und *Beim Kühlen* |
| **Verhalten** | Der Ventilator läuft auf *Stufe* (Standard 30 %) und stoppt, sobald die Bedingung entfällt |

Mit einem zweiten Fühler, etwa unter der Decke, läuft er nur, wenn der Unterschied zum Raumfühler mindestens *Einschalten ab
Unterschied* (Standard 1,5 K) beträgt. Er stoppt unter *Ausschalten unter Unterschied* (Standard 0,5 K).

Ein von Hand eingeschalteter Ventilator bleibt unberührt, ThermGenie stoppt nur, was es selbst gestartet hat. Läuft die
Nachtkaskade mit demselben Ventilator, hat sie Vorrang.

### Hitzeschutz

Startet die Kühlung vorausschauend, wenn es heiß ist und jemand auf dem Heimweg ist. Benötigt werden *Gefühlte Temperatur*,
*Entfernung von zu Hause* und *Anwesenheit*. **Alle** Bedingungen müssen erfüllt sein:

- Gefühlte Temperatur über *Starten über* (Standard 23,2 °C), seit mindestens 20 Minuten
- Anwesenheit ist `not_home`, seit mindestens 20 Minuten
- Entfernung unter *Nur unter* (Standard 100 km)
- Thermostat seit mindestens 30 Minuten aus, Fenster zu
- Zuletzt verwendetes Profil ist Kühlen, oder die Sperre für [warme Tage](#warme-tage) ist aktiv
- Uhrzeit zwischen *Frühestens um* und *Spätestens bis* (Standard 08:00 bis 20:00). Liegt das Ende vor dem Anfang, läuft
  das Zeitfenster über Mitternacht
- Letzter Start liegt mindestens 12 Stunden zurück

Dann startet das Thermostat im Kühlen mit Profil Eco und meldet dies per Push. Springt das Klimagerät nicht an, erhalten Sie
eine dringende Meldung.

### Entfeuchtungsgrenze

Beendet die Betriebsart Trocknen, bevor die Luft zu trocken wird. Das geschieht, wenn der *Taupunkt* unter *Stoppen unter*
(Standard 9 °C) oder die *Luftfeuchte* unter *Stoppen unter* (Standard 40 %) liegt, jeweils seit 20 Minuten. Das Thermostat
geht aus und meldet dies per Push. Ein Fühler genügt.

### Nachtkaskade

Regelt das Schlafklima, indem ein Ventilator die feine, schnelle Arbeit übernimmt und das Klimagerät nur langsam folgt. So
bleibt es leise und das Klimagerät läuft möglichst wenig.

**Benötigt:** *Schlaf-Fokus*, *Ventilator*, *Anwesenheit*, *Gefühlte Temperatur am Bett* und *Echte Temperatur am Bett*.
Optional sind *Fühler, die aktuell sein müssen* und *Schlafbeginn*.

**Läuft nur, wenn** der Schlaf-Fokus an ist, der **Ventilator bereits läuft** (er wird nicht von der Kaskade eingeschaltet),
jemand zu Hause ist und mindestens ein Fühler in den letzten 90 Minuten gemeldet hat. Fehlt ein Temperaturwert, rechnet sie
mit 23 °C.

**Ablauf alle 5 Minuten:**

1. **Nullpunkt:** *Nullpunkt* (Standard 22,4 °C) plus *Wanderung je Stunde Schlaf* (Standard 0,15 K), bis 7 Stunden. Der Körper
   braucht zum Morgen hin weniger Kühlung.
2. **Bedarf:** Der Abstand der gefühlten Temperatur zum Nullpunkt ergibt 0 bis 100 %. Bei 2 K sind es 100 %.
3. **Grenzen:** Der Ventilator bleibt zwischen *Lüfter mindestens* (15 %) und *Lüfter höchstens* (60 %). Während des Kühlens gilt
   *Lüfter mindestens beim Kühlen* (30 %). In einer Hitzenacht ab *Hitzenacht ab* (24 °C echt) sind *Lüfter höchstens in
   Hitzenächten* (80 %) erlaubt. Unter *Zu kalt unter* (21 °C echt) oder bei kaum Bedarf wird auf das Minimum gedrosselt.
4. **Ventilator:** Ein Befehl geht nur hinaus, wenn er sich um mindestens 8 % ändert.
5. **Klimagerät:** Nur im Kühlen und nur alle 15 Minuten. Reicht der Ventilator nicht, sinkt der Sollwert um 0,5 K. Ist der Bedarf
   unter dem Minimum des Kühlens, steigt er um 0,5 K bis zum Komfort-Wert.

**Untergrenze des Klimageräts:** *ab Schlafbeginn* 20,5 °C, *ab 4 Stunden* 21 °C, *ab 6 Stunden* 22 °C, und nie mehr als 2 K unter
dem Komfort-Wert.

**Am Morgen:** Geht der Schlaf-Fokus nach mehr als 3 Stunden aus, stoppt der Ventilator. Das Thermostat geht zurück auf Komfort
und aus. Eine laufende Heizung bleibt davon unberührt. Das Logbuch zeigt jeden Durchlauf mit allen Werten.

## 7. Schutz und Überwachung

### Heizsperre

Für Räume, die nicht beheizt werden sollen. Sie wird mit dem Schalter *Heizsperre* unter den Einstellungen des Geräts
oder unter *Konfigurieren → Heizsperre* geschaltet. Wie alle Einstellungen wird der Schalter Sprachassistenten nicht von
selbst freigegeben. Beim Umschalten startet das Thermostat neu.

**Heizen wird abgelehnt**, egal ob von Karte, Automation oder Sprachassistent. Aus und Kühlen bleiben möglich. Die
**Geräte werden immer gehalten** (siehe unten).

**Wird die Heizung dennoch aktiv oder öffnet ein Ventil:**

1. Das Gerät wird sofort geschlossen, es folgt eine dringende Push-Meldung.
2. ThermGenie wartet *Wartezeit auf das Schließen* (Standard 300 s) auf das Ventil.
3. Bleibt es offen, wird der Befehl wiederholt und erneut gewartet.
4. Bleibt es weiter offen, folgt ein kritischer Alarm, der auch Ruhemodi durchbricht, und eine Sprachausgabe.

**Frost:** Fällt der Raum auf *Frostschutz beginnt bei* (Standard 6 °C), ist die Sperre ausgesetzt und es wird bis *Frostschutz
endet bei* (Standard 8 °C) geheizt. Danach gilt die Sperre wieder. Sie erhalten eine Meldung, mit Hinweis, falls das Fenster
offen steht. Der Binärsensor *Frostschutz aktiv* zeigt diesen Zustand.

### Gerät halten

Mit *Gerät gegen Verstellen halten* setzt ThermGenie jede Änderung am Gerät sofort zurück und vermerkt dies im Logbuch. Geräte
ohne Aus-Modus werden über ihren niedrigsten Sollwert geschlossen.

Direkt nach einem eigenen Befehl wartet ThermGenie 30 Sekunden, weil Funkgeräte kurz noch den alten Wert melden können.
**Grenze:** ThermGenie erkennt nur, was das Gerät meldet. Manche Funkthermostate melden Änderungen am Drehrad nicht zuverlässig.
Eine hinterlegte Ventilstellung deckt diese Fälle ab.

### Ventilüberwachung

Hinterlegen Sie unter *Gerät halten und Ventile* für jeden Heizkörper einen Sensor mit der Ventilöffnung in Prozent.

Ein Heizkörper **soll geschlossen sein**, wenn er aus ist oder ThermGenie ihn schließt, weil der Raum deutlich zu warm ist.
Steht das Ventil dann mindestens auf *Ventil gilt als offen ab* (Standard 5 %), und das *Warnen nach* (Standard 30 Minuten) lang,
gibt es eine dringende Meldung. Der Binärsensor *Ventil schließt nicht* wird aktiv. Schließt das Ventil, wird er wieder inaktiv
und das Logbuch vermerkt dies.

Auch ohne Ventilsensor achtet ThermGenie auf den **Raum selbst**: Heizt seit 45 Minuten nichts und wird es trotzdem stetig wärmer
(mindestens 0,7 °C in 45 Minuten und noch steigend), steht vermutlich ein Ventil offen, obwohl es „zu“ meldet, etwa nach einem
Firmware-Update oder Reset eines Thermostats, das dabei seine Kalibrierung verloren hat. Dann kommt eine dringende Meldung, und sind Ventilsensoren hinterlegt,
*Ventil schließt nicht* wird aktiv (Eintrag `room`). Nachwärme, die nach einer halben Stunde abflacht, Duschen (die Luftfeuchte steigt mit)
und Sprünge des Sensors lösen nichts aus. Sinkt die Temperatur wieder, ist die Warnung vorbei.

Heizen Geräte den Raum mit, etwa ein PC, ein 3D-Drucker oder ein Rack, wählen Sie deren Leistungssensoren unter
*Abwärme-Quellen*. Geben sie im Mittel der letzten 45 Minuten mindestens *Abwärme zählt ab* (Standard 150 W) ab, gilt
ein wärmer werdender Raum als von ihnen geheizt, und es kommt keine Warnung. Ein Sensor, der nichts meldet, zählt als 0 W.

Unter Direktsteuerung heizt ein Raum, solange ThermGenie seinem Ventil eine Öffnung über 0 % gibt, egal was das Thermostat
selbst meldet: Ein Sonoff TRVZB, das über seinen Öffnungsgrad gesteuert wird, meldet oft „idle“, obwohl sein Ventil offen steht.

Ein Ventil, das nur über seinem Stellwert noch offen steht, gilt nicht als Fehler: Thermostatventile schließen oft erst einige Kelvin
darüber. Bekommen Sie trotzdem Warnungen, obwohl alles in Ordnung ist, erhöhen
Sie die Grenze oder die Wartezeit. In einem Raum mit Heizsperre löst ein offenes Ventil die Sperre aus.

### Ausfälle

| Ausfall | Verhalten |
| --- | --- |
| **Raumfühler** fehlt kurz (bis 15 Minuten, etwa beim Neustart von Zigbee2MQTT) | Es wird mit dem letzten Wert weitergeregelt. Fehlt er direkt nach dem Start von Home Assistant noch, bleiben die Geräte so lange unverändert. Sobald er meldet, wird sofort geregelt. |
| **Raumfühler** meldet nichts mehr | Die Geräte erhalten den Sollwert und regeln selbst, direkt gesteuerte Ventile höchstens bis zur *Größten Ventilöffnung*. Binärsensor *Raumfühler ausgefallen*. Der Fühler wird in jedem Regeltakt geprüft, auch wenn das Thermostat aus ist, das Fenster offen steht oder ein warmer Tag die Heizung sperrt: In einem Raum mit Heizsperre sieht ohne ihn niemand den Frost. |
| **Raumfühler** oder ein anderer Fühler meldet keine Zahl (`nan`, `inf`, Text) | Der Wert zählt als fehlend, wie *nicht verfügbar*. |
| **Interner Fehler** in einem Schritt der Regelung | Nur dieser Schritt fällt aus, alle anderen und alle übrigen Geräte laufen weiter. Störung *Interner Fehler*, Einzelheiten im Home-Assistant-Protokoll. Bitte melden. |
| **Fensterkontakt** nicht erreichbar | Bis 30 Minuten gilt sein letzter Stand, danach zählt das Fenster als geschlossen. Störung *Fensterkontakt nicht erreichbar*, bis er wieder meldet. |
| **Feuchtefühler** meldet 12 Stunden nichts oder einen Wert außerhalb von 0 bis 100 % | Der Wert wird nicht mehr verwendet. Geregelt wird nach der Temperatur, Humidex und gefühlte Temperatur entfallen. |
| **Feuchtefühler** oder Raumfühler ist *nicht verfügbar* | Die Sensoren Humidex, Taupunkt und Gefühlte Temperatur sind ebenfalls *nicht verfügbar*. Das Thermostat selbst bleibt bedienbar. |
| **Außenfühler** meldet 12 Stunden nichts | Eine Warme-Tage-Sperre wird aufgehoben, bis er wieder meldet. |
| **Ein Gerät** ist nicht erreichbar | Die übrigen laufen weiter. Kommt es zurück, wird es sofort angeglichen. |
| **Befehl** schlägt fehl | Er wird im nächsten Regeltakt wiederholt. |
| **Befehl** kommt nicht an (das Gerät meldet den neuen Sollwert nie zurück) | Nach drei Minuten wird er erneut gesendet. Nach drei erfolglosen Versuchen gilt das Gerät als *nimmt keine Befehle an*. |
| **Antwort** in Thermal Wellbeing, während der Raumfühler schweigt | Sie wirkt für heute, wird aber nicht dauerhaft gelernt (Ausnahme *Raumfühler ausgefallen*). |

Jede Störung (Raumfühler ausgefallen, Fensterkontakt nicht erreichbar, Gerät nicht erreichbar, Gerät nimmt keine Befehle an, Ventil schließt nicht, Heizkörper wird nicht warm, interner Fehler) schaltet den Binärsensor *Störung* ein (ein nicht erreichbares Gerät erst nach fünf Minuten, damit ein Neustart nicht rot aufleuchtet), Attribut `faults` mit der Liste. Die Karte zeigt sie rot auf der Kachel („Achtung: …“) und als Kasten im Popup. Für eigene Warnungen genügt eine Automation auf *Störung*.

*Heizkörper wird nicht warm* (Ventilsteuerung): Das Ventil steht seit einer Stunde mindestens halb offen, der Raum liegt mindestens 0,3 K unter dem Ziel und ist seit seinem tiefsten Stand eine Stunde lang nicht um 0,1 K gestiegen. Kühlt der Raum trotz offenem Ventil immer weiter aus, kommt die Warnung nach zwei Stunden. Ist das Ventil selbst nicht erreichbar, plant die Ventilsteuerung so lange nicht weiter. Meist ist der Vorlauf kalt (Heizung aus, Störung am Kessel) oder das Ventil klemmt. Unabhängig davon korrigiert die Ventilsteuerung schnell, wenn ein kalter Raum trotz geöffnetem Ventil nicht wärmer wird: Bei kleiner Öffnung gibt ein Ventil oft viel weniger Wärme, als das Modell erwartet. Das gilt auch, solange das Modell den Raum noch lernt und der einfache Regler fährt: Liegt der Raum mehr als 0,3 K unter dem Ziel und steigt nicht, öffnet das Ventil um bis zu 20 Prozentpunkte je Kelvin und Stunde weiter, auch bei begrenzter größter Ventilöffnung. Die Wartezeit dafür beginnt nur neu, wenn das Ventil weiter öffnet; verschiebt die Planung es um eine Stufe oder schließt sie es etwas, wartet ein kalter Raum nicht erneut.

*Größte Ventilöffnung* (Direktsteuerung, Standard 100 %): Für einen Heizkörper, der für seinen Raum sehr stark ist, etwa ein großer Heizkörper in einem kleinen Schlafzimmer. Der einfache Regler arbeitet dann nur im kleineren Bereich (bei 30 % wird aus „halb auf“ 15 %), und auch der gelernte Plan öffnet nie weiter. Das Aufheizen eines kalten Raums öffnet genau bis zu diesem Wert, auch direkt nach einem Neustart und solange der einfache Regler regelt. So kommt die Wärme in kleinen Schüben, und der Raum schießt nicht über, wenn der Fühler eine Änderung erst spät meldet. Die Warnung *Heizkörper wird nicht warm* richtet sich nach diesem Bereich.
| **Home Assistant** startet neu | Betriebsart, Profile, I-Anteil und abgeschaltete Automatiken bleiben erhalten. Eine laufende Messphase der Optimierung geht verloren. |

## 8. Entitäten und Dienste

Geben Sie an Sprachassistenten und Matter-Brücken nur die `climate`-Entität frei. Welche Betriebsarten dort erscheinen, bestimmen
die Brücke und der Assistent.

### Sensoren

| Entität | Inhalt | Voraussetzung |
| --- | --- | --- |
| Humidex, Taupunkt, Gefühlte Temperatur | Rechenwerte. *Nicht verfügbar*, solange der Raumfühler oder der Feuchtefühler es ist | Feuchtefühler |

### Diagnose

| Entität | Inhalt | Voraussetzung |
| --- | --- | --- |
| Gesperrt durch | Keine, Fenster oder Warme Tage | |
| Stellwert *Gerät* | Letzter Befehl; Attribute: Versatz, Bremse, I-Speicher | Je Gerät |
| Störung | Ein/Aus; Attribut `faults` mit allen Störungen | |
| Raumfühler ausgefallen | Ein/Aus | |
| Frostschutz aktiv | Ein/Aus | Heizsperre |
| Ventil schließt nicht | Ein/Aus | Ventilsensor |
| Nächstes Aufheizen | Zeitpunkt | Wecker oder Schlaf |
| Überschwingen, Bremsfaktor | Letzte Heizphase, gelernter Faktor | Lernende Bremse |
| Optimierung, Aktuelles kp, Aktuelles ki | Siehe [Regelung optimieren](#regelung-optimieren) | Heizgeräte |

### Dienste

| Dienst | Wirkung |
| --- | --- |
| `climate.set_hvac_mode`, `set_temperature`, `set_preset_mode`, `turn_on`, `turn_off` | Standarddienste, bei Heizsperre wird Heizen abgelehnt |
| `thermgenie.set_routine` | Schaltet eine Automatik: `sleep`, `wake`, `way_home`, `guard`, `cascade`, `dry`, `air` |
| `thermgenie.reset_learning` | Vergisst Bremsfaktoren und Optimierung |

```yaml
action: thermgenie.set_routine
target:
  entity_id: climate.wohnzimmer
data:
  routine: way_home
  enabled: false
```

## 9. Meldungen

Hinterlegen Sie einen *Push-Dienst* (`notify.…`). Für Sprachausgabe kommen *Sprachausgabe-Dienst* und *Lautsprecher* hinzu.
Gesprochen wird nur, wenn jemand zu Hause ist und *Keine Sprachausgabe, wenn an* nicht aktiv ist.

| Anlass | Push | Logbuch | Sprache |
| --- | --- | --- | --- |
| Hitzeschutz gestartet | Normal | Ja | |
| Hitzeschutz fehlgeschlagen | Dringend | Ja | |
| Entfeuchten beendet | Normal | Ja | |
| Ventil schließt nicht | Dringend | Ja | |
| Heizsperre hat abgeschaltet | Dringend | Ja | |
| Frostschutz beginnt | Dringend | Ja | |
| Ventil klemmt bei Heizsperre | Kritisch | Ja | Ja |
| Gerät zurückgesetzt, Nachtkaskade, Optimierung | | Ja | |

Dringende und kritische Stufen sind Angaben im Format der iOS-Companion-App. Andere Empfänger ignorieren sie.

## 10. Fehlersuche

| Beobachtung | Mögliche Ursache |
| --- | --- |
| Raum erreicht das Ziel nicht | Korrektur am Limit (*Größte Sollwert-Verschiebung*), Stellwert unter Diagnose prüfen. Gerät am Maximum oder keine Heizleistung. |
| Raum schießt über das Ziel | Bremse ist standardmäßig aus: *D-Anteil* erhöhen, etwa auf 0,5, und lernen lassen |
| Stellwert steht auf dem Minimum des Geräts | Der Raum liegt über dem Sollwert, beim Schließen um mindestens 0,2 K. Das ist Absicht. |
| Regelung reagiert träge | Regeltakt und kleinster Schritt prüfen. Änderungen unter 0,5 K gehen nicht hinaus. |
| Heizt nicht trotz Betriebsart Heizen | *Gesperrt durch* unter Diagnose prüfen. Fenster offen oder warme Tage? Heizquelle richtig? |
| Klimaanlage heizt nicht | *Heizen mit* prüfen. Bietet das Gerät den Modus `heat` an und ist es erreichbar? |
| Raumtemperatur auf der Karte stimmt nicht mit dem Fühler überein | *Regeln nach* steht auf Humidex oder Gefühlte Temperatur. |
| Abwesenheit senkt nicht ab | *Schlafen* ist nicht hinterlegt, oder die Automatik ist aus. |
| Aufheizen zum Wecken passiert nicht | Thermostat ist aus oder steht auf Kühlen. Wecker liegt in der Vergangenheit. |
| Nachtkaskade tut nichts | Der Ventilator muss laufen. Fokus an, jemand zu Hause, Fühler aktuell? Logbuch prüfen. |
| Hitzeschutz startet nicht | Alle Bedingungen müssen gleichzeitig zutreffen, siehe [Hitzeschutz](#hitzeschutz). |
| Warnung „Ventil schließt nicht“ ohne echten Fehler | Das Ventil regelt selbst. Grenze oder Wartezeit erhöhen. |
| Optimierung zeigt lange nur „Misst“ | Es braucht fünf saubere Phasen ab 0,5 K Abstand. Diagnose-Attribut *phases* prüfen. |
| Einstellung fehlt auf der Geräteseite | Zunächst deaktiviert: In der Entitätenliste aktivieren. Bei Heizsperre sind Heizwerte ausgeblendet. |
| Karte zeigt alten Stand | Browser-Cache leeren oder die App neu laden. |

**Reparaturen und Diagnose:** Jede Störung der Karte erscheint auch unter *Einstellungen → Reparaturen* und verschwindet von
selbst, sobald sie behoben ist. Für eine Fehlermeldung die Diagnose am ThermGenie-Gerät herunterladen (*⋮ → Diagnose
herunterladen*). Sie enthält Einstellungen, Zustand, Störungen und das Gelernte; Benachrichtigungsdienst und
Anwesenheits-Entität bleiben draußen.

## 11. Wie die Daten aktuell bleiben

ThermGenie fragt nichts im Takt ab. Es folgt den Zustandsänderungen von Raumfühler, Geräten, Fensterkontakt und den übrigen
Entitäten und regelt zusätzlich in jedem *Regelzyklus* (Standard 5 Minuten). Ein Raumfühler, der länger als die
*Fühler-Zeitgrenze* (Standard 120 Minuten) nichts meldet, gilt als ausgefallen. Geänderte Einstellungen gelten ohne Neustart;
Gelerntes wird eine halbe Minute nach einer Änderung und beim Beenden von Home Assistant gespeichert.

## 12. Beispiele und Anwendungsfälle

**Ein Raum, mehrere Heizkörper:** Wohnzimmer und Küche als offener Bereich mit zwei Heizkörperthermostaten und einem Fühler an
der Couch. ThermGenie regelt beide auf den Couch-Fühler, jeden mit eigenem Versatz.

**Heizen und Klimaanlage:** ein Schlafzimmer mit Heizkörper und Klimaanlage. Im Winter heizt der Heizkörper, im Sommer kühlt die
Klimaanlage, und die Nachtkaskade kühlt mit dem Ventilator, während du schläfst.

**Sagen, wie es sich anfühlt:** Mit *Thermal Wellbeing* reicht ein Knopf im Dashboard oder ein Sprachbefehl:

```yaml
action: thermgenie.feel
target:
  entity_id: climate.wohnzimmer
data:
  feeling: cool  # cold, cool, good, warm oder hot
```

**Urlaub:** das Aufwärmen zum Wecker abschalten, solange du weg bist, zum Beispiel aus einem Kalender:

```yaml
action: thermgenie.set_routine
target:
  entity_id: climate.schlafzimmer
data:
  routine: wake
  enabled: false
```

## 13. Bekannte Grenzen

- Ein Thermostat pro Raum mit einem Raumfühler. Meldet der Fühler nichts, regeln die Geräte selbst.
- Höchstens sechs Heizkörperthermostate und eine Klimaanlage pro Raum.
- Die direkte Ventilsteuerung braucht Geräte, die die Ventilöffnung als Zahl-Entität anbieten (etwa ein Sonoff TRVZB über
  Zigbee2MQTT). Geräte ohne, wie das HM-CC-RT-DN, werden über ihren Sollwert geregelt.
- Sollwertänderungen unter 0,5 K werden nicht gesendet, um Batterien und Funk zu schonen.
- Dringende und kritische Meldungen nutzen das Format der iOS-Companion-App, andere Empfänger senden sie als normale Meldung.
- Wird ein Thermostat gelöscht, ist auch sein Gelerntes weg.

## 14. Entfernen

1. *Einstellungen → Geräte & Dienste → ThermGenie*, jedes Thermostat mit *⋮ → Löschen* entfernen. Entitäten, Gerät und
   Gelerntes gehen mit. Die Heizkörperthermostate behalten ihren letzten Sollwert.
2. Die ThermGenie-Karte aus den Dashboards nehmen.
3. In HACS ThermGenie öffnen, *⋮ → Entfernen* wählen und Home Assistant neu starten.
