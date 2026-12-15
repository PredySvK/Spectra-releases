# AI agenti (MCP)

AI asistent jako Claude, Cursor nebo Codex může s projekty Spectry pracovat za vás: otevřít projekt, najít měření, spočítat výsledky, přečíst jejich hodnoty a exportovat je. Běžnými slovy mu řeknete, co chcete; které nástroje Spectry použije a v jakém pořadí, si zvolí sám. Okno Spectry nemusí být otevřené.

Spectra se s asistentem spojuje přes **MCP** (Model Context Protocol), standardní způsob, jak AI aplikace používají nástroje jiných programů. Stačí to jednou nastavit: [Připojení klienta](topic:ai_agents/connect).

| Pojem | Význam |
|---|---|
| **Klient** | Aplikace, ve které s AI píšete: Claude desktop, Claude Code, Cursor, Codex. |
| **Agent** | AI, která v klientovi pracuje. |
| **Nástroj** | Jedna činnost, kterou Spectra agentovi nabízí. Nástroje si agent vybírá sám. |

## Nástroje

| Nástroj | Co dělá |
|---|---|
| **Otevřít projekt** | Otevře projekt nebo založí nový; na požádání ho ukáže i v okně Spectry. |
| **Popsat** | Řekne, co projekt obsahuje: měření, Test setupy, metadata, výběry, result sety, DSP parametry. |
| **Najít měření** | Hledá v Data Poolu podle metadat. |
| **Uložit výběr** | Uloží nalezená měření jako [výběr](topic:selections/intro). |
| **Spočítat** | Spočítá spektrum, řezy řádů, spektrogram nebo Overall Level nad výběrem a uloží ho jako [result set](topic:results/intro). |
| **Vyhodnotit** | Čte čísla z křivek jako karta [Evaluation](topic:evaluation/intro): maximum, top N maxim, zadané řády, dominantní řády. |
| **Exportovat** | Zapíše křivky do CSV, vyhodnocení do XLSX nebo graf do PNG. |
| **Report** | Sestaví z Report template prezentaci PowerPointu o jednom měření, např. Order analysis: spočítá spektrogram, Overall Level a řezy dominantních řádů a nechá je v projektu jako result sety; nebo Measurement comparison: porovná více měření, jedna křivka na měření, se snímkem Overview a tabulkami Max. |
| **Upravit Data Pool** | Přidá soubory a složky, znovu načte datové složky. |
| **Změnit DSP parametry** | Změní parametry výpočtu, které používáte i v okně Spectry. |
| **Smazat** | Smaže výběr nebo result set; Spectra se vás nejdřív zeptá. |
| **Uložit Import template** | Založí novou [Import template](topic:import/template_wizard) pro tabulkové soubory. |
| **Úloha** | Sleduje nebo zruší dlouhý výpočet běžící na pozadí. |
| **Uložit projekt** | Potvrdí, že je projekt uložený. |

Agent nikdy nevidí surový signál, neodebírá měření z Data Poolu a nemění DSP Defaults.
