# SyncTool

Lekkie narzędzie okienkowe do synchronizacji folderów w systemie Windows. Folder A jest źródłem (master), a folder B kopią (slave).

## Działanie

- Nowe i zmienione pliki z A są kopiowane do B; niezmienione pliki są pomijane.
- Daty modyfikacji plików są zachowywane.
- Domyślnie włączone usuwanie usuwa z B pliki i foldery, których nie ma w A. Opcję można wyłączyć przed synchronizacją.
- Przed rozpoczęciem synchronizacji aplikacja wyświetla potwierdzenie, w tym informację o usuwaniu.
- Podczas synchronizacji widoczny jest pasek aktywności, a komunikat pokazuje etap, procent przetworzonych plików oraz liczbę skopiowanych i niezmienionych plików.
- Foldery A i B nie mogą być takie same ani jeden zawierać drugiego.
- Dowiązania symboliczne i inne nietypowe elementy systemu plików nie są obsługiwane; ich wykrycie przerwie synchronizację z komunikatem.
- Niedostępne podfoldery i elementy są pomijane, a synchronizacja pozostałej części jest kontynuowana. Aplikacja wyświetli ich listę, a odpowiadająca im zawartość w B nie zostanie usunięta.
- Nazwane pary folderów można zapisywać, wybierać z listy i usuwać. Lista jest przechowywana w `%APPDATA%\SyncTool\profiles.json`.

Porównanie plików używa rozmiaru i czasu modyfikacji. Jeśli oba są takie same, plik jest pomijany.
Skanowanie obu folderów odbywa się równolegle, a aktualizacje interfejsu są ograniczane dla dużych zestawów plików,
aby porównywanie wielu tysięcy elementów nie blokowało aplikacji komunikatami o każdym pliku.

## Uruchomienie z kodu

Wymagany jest Python 3 z Tkinterem:

```powershell
py -3 app.py
```

Testy synchronizacji:

```powershell
py -3 -m unittest discover -s tests -v
```

## Budowanie pliku EXE

Na Windowsie z zainstalowanym Pythonem i Tkinterem uruchom `build.bat`. Skrypt doinstaluje PyInstaller i utworzy samodzielny plik okienkowy:

```text
dist\SyncTool.exe
```

Gotowego EXE nie trzeba uruchamiać przez konsolę ani instalować osobno Pythona na komputerze docelowym.
