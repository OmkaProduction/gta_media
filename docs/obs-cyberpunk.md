# Nagrywanie Cyberpunka w OBS: krok po kroku

Pobierz OBS Studio (darmowy, oficjalna strona): **https://obsproject.com/download**
Instalator dla Windows, przy pierwszym uruchomieniu kreator możesz zamknąć („Anuluj”), wszystko ustawimy ręcznie.

## 1. Scena i źródło gry

1. Uruchom Cyberpunka (najlepiej w trybie **Bez ramki / Borderless**, wtedy przechwytywanie działa najpewniej).
2. W OBS w oknie **Źródła** kliknij **+** → **Przechwytywanie gry** → OK.
3. Tryb: **Przechwyć określone okno** → okno: `[Cyberpunk2077.exe]` → OK.
4. Jeśli obraz jest czarny: uruchom OBS jako administrator.

## 2. Dźwięk: gra i mikrofon na osobnych ścieżkach

To ważne: pipeline osobno słucha gry (strzały, wybuchy) i Twojego głosu (reakcje).

1. **Ustawienia → Dźwięk**: „Dźwięk z pulpitu” = Domyślne, „Mikrofon/Wejście audio” = Twój mikrofon.
2. W mikserze (dół okna) kliknij **⋮** przy dowolnym suwaku → **Zaawansowane właściwości dźwięku**.
3. W kolumnie **Ścieżki**:
   - Dźwięk z pulpitu: zaznacz tylko **1**
   - Mikrofon: zaznacz tylko **2**

Komentarz głosem jest opcjonalny. Bez gadania też działa, ale krzyk / śmiech przy akcji pomaga wybrać najlepsze momenty.

## 3. Nagrywanie (jakość i plik)

**Ustawienia → Wyjście** → Tryb wyjścia: **Zaawansowany** → zakładka **Nagrywanie**:

| Opcja | Ustaw |
|---|---|
| Ścieżka nagrania | np. `D:\Nagrania\Cyberpunk` |
| Format nagrania | **Hybrid MP4** (jeśli go nie ma: **MKV**, przetrwa crash gry) |
| Ścieżki dźwięku | zaznacz **1** i **2** |
| Koder wideo | karta NVIDIA: **NVIDIA NVENC H.264**, AMD: **AMD HW H.264**, Intel: **QuickSync H.264** |
| Kontrola przepływności | **CQP**, poziom **20** |
| Interwał klatek kluczowych | **2 s** |
| Preset | P5 (lub „Jakość”) |

**Ustawienia → Wideo**: rozdzielczość bazowa i wyjściowa **1920x1080**, FPS **60**.
Godzina nagrania to ok. 4–6 GB.

## 4. Replay buffer, czyli „zapisz to, co właśnie się stało”

Najwygodniejszy sposób: grasz normalnie, a gdy zdarzy się coś fajnego, wciskasz jeden klawisz i OBS zapisuje **ostatnią minutę**.

1. **Ustawienia → Wyjście → zakładka Bufor powtórek**: zaznacz **Włącz bufor powtórek**, Maks. czas: **60 s**.
2. **Ustawienia → Skróty klawiszowe** → „Bufor powtórek” → **Zapisz powtórkę**: ustaw klawisz, np. **F8** albo boczny przycisk myszy (sprawdź, że gra go nie używa).
3. Przed graniem kliknij w OBS **Uruchom bufor powtórek** (prawy dół, „Sterowanie”).
4. Strzelanina, wybuch, pościg, dziwny glitch → **F8**. Najlepiej 3–5 s po akcji, żeby złapać też reakcję.

Pliki z bufora trafiają do tego samego folderu co nagrania (krótkie, 60 s, łatwe do wysłania).
Możesz też po prostu nagrywać całą sesję (**Rozpocznij nagrywanie**): pipeline sam znajdzie momenty, tylko pliki są duże.

## 5. Co nagrywać

Akcja na ekranie: strzelaniny, zabójstwa kataną / ostrzami modliszki, hakowanie, wybuchy, pościgi i wypadki autem / motorem,
chaos z NCPD, fizyka ragdoll, dziwne reakcje NPC, glitche. Unikaj ekwipunku, mapy, dialogów i długich przerywników.

## 6. Wysyłka plików

1. Wrzuć nagrania do folderu na **Google Drive** (np. „Cyberpunk nagrania”).
2. Udostępnij folder: **Każdy, kto ma link → Przeglądający**.
3. Wyślij link w wątku. Rolki zrobię z niego (albo: GitHub → Actions → **Reels** → Run workflow, wklej link).
   Jeden link to maks. 50 plików.

## Alternatywa: NVIDIA ShadowPlay (aplikacja NVIDIA)

Alt+Z → Ustawienia → **Natychmiastowa powtórka** (Instant Replay) włączona, długość 1 min, zapis: **Alt+F10**.
W ustawieniach dźwięku zaznacz **osobne ścieżki** (gra i mikrofon oddzielnie). Reszta tak samo.
