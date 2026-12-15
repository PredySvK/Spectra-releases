# Práce s agenty

Uveďte celou cestu k projektu a řekněte, co chcete, například:

- *„Otevři C:\Tests\Gearbox.nvhproject a řekni mi, co obsahuje."*
- *„Najdi rozběhy z Test setupu Gearbox a spočítej řády 2 a 4."*
- *„Které měření má nejvyšší 2. řád? Vypiš top 5."*
- *„Exportuj řezy řádů jako PNG a maxima do XLSX."*
- *„Udělej report order analysis z běhu 12."*
- *„Přidej do Data Poolu složku D:\Data\Week 12."*

Dlouhý výpočet běží na pozadí; agent na něj počká. Co agent spočítal, najdete po otevření projektu v [Result Pool](topic:results/intro).

## Pozor

- **Bez Zpět.** Spectra uloží projekt po každé změně, kterou agent udělá. Před větší prací si projekt zálohujte.
- **DSP parametry jsou společné.** Když je agent změní, počítá s novými hodnotami i vaše okno Spectry. Žádejte změnu, jen když ji chcete; pro jeden výpočet může agent použít jiné hodnoty, aniž by měnil vaše.
- **Projekt otevřený v okně Spectry.** Agent ho může jen číst, ve stavu naposledy uloženém, a nemůže ho měnit. Aby agent mohl zapisovat, zavřete projekt v okně.
- **Data odcházejí k poskytovateli AI.** Co agent přečte — názvy souborů, metadata, vyhodnocená čísla — se posílá poskytovateli AI modelu. Surové signály a celé křivky ne; křivky zůstávají v souborech na vašem disku.
