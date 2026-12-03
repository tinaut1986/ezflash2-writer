"""Write the GBA loader's texts in its languages to loader/source/lang_data.c (Latin-1 codes, which is what the
loader's fonts are indexed by; see tools/build_font.py). The generated file is committed.

    python tools/build_lang.py

The language order is the one stored in the settings block (ezflash2/own_loader.py LOADER_LANGUAGES must match).
"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / 'loader' / 'source' / 'lang_data.c'

LANGS = ['es', 'en', 'fr', 'de', 'it', 'pt']
NAMES = ['Español', 'English', 'Français', 'Deutsch', 'Italiano', 'Português']

# key: one text per language, in LANGS order
TEXTS = {
    'NO_GAMES': ['No hay juegos en la tarjeta.', 'No games on the cart.', 'Aucun jeu sur la carte.',
                 'Keine Spiele auf der Karte.', 'Nessun gioco sulla scheda.', 'Não há jogos no cartucho.'],
    'SAVE': ['Partida: ', 'Save: ', 'Sauv. : ', 'Stand: ', 'Salv.: ', 'Save: '],
    'NO_SAVE': ['Sin partida', 'No save', 'Sans sauv.', 'Kein Stand', 'Senza salv.', 'Sem save'],
    'PLAY': ['Jugar', 'Play', 'Jouer', 'Spielen', 'Gioca', 'Jogar'],
    'LOADING': ['Cargando ', 'Loading ', 'Chargement : ', 'Lade ', 'Avvio di ', 'Carregando '],
    'SETTINGS': ['Ajustes', 'Settings', 'Réglages', 'Einstellungen', 'Impostazioni', 'Ajustes'],
    'DATETIME': ['Fecha y hora', 'Date and time', 'Date et heure', 'Datum und Uhrzeit', 'Data e ora', 'Data e hora'],
    'LANGUAGE': ['Idioma', 'Language', 'Langue', 'Sprache', 'Lingua', 'Idioma'],
    'DAY': ['Día', 'Day', 'Jour', 'Tag', 'Giorno', 'Dia'],
    'MONTH': ['Mes', 'Month', 'Mois', 'Monat', 'Mese', 'Mês'],
    'YEAR': ['Año', 'Year', 'Année', 'Jahr', 'Anno', 'Ano'],
    'HOUR': ['Hora', 'Hour', 'Heure', 'Stunde', 'Ora', 'Hora'],
    'MINUTES': ['Minutos', 'Minutes', 'Minutes', 'Minuten', 'Minuti', 'Minutos'],
    'CLOCK_HELP': ['Izquierda/derecha: campo    Arriba/abajo: cambiar', 'Left/right: field    Up/down: change',
                   'Gauche/droite : champ    Haut/bas : modifier', 'Links/rechts: Feld    Hoch/runter: ändern',
                   'Sinistra/destra: campo    Su/giù: cambia', 'Esquerda/direita: campo    Cima/baixo: mudar'],
    'SAVE_BACK': ['A: guardar      B: volver', 'A: save      B: back', 'A : enregistrer      B : retour',
                  'A: speichern      B: zurück', 'A: salva      B: indietro', 'A: salvar      B: voltar'],
    'CHOOSE_BACK': ['A: elegir      B: volver', 'A: choose      B: back', 'A : choisir      B : retour',
                    'A: wählen      B: zurück', 'A: scegli      B: indietro', 'A: escolher      B: voltar'],
    'TIME_SAVED': ['Hora guardada.', 'Time saved.', 'Heure enregistrée.', 'Uhrzeit gespeichert.', 'Ora salvata.',
                   'Hora salva.'],
    'LANG_SAVED': ['Idioma guardado.', 'Language saved.', 'Langue enregistrée.', 'Sprache gespeichert.',
                   'Lingua salvata.', 'Idioma salvo.'],
    'NOT_KEPT': ['No se guarda: la SRAM está llena.', 'Not kept: the SRAM is full.', 'Non conservé : SRAM pleine.',
                 'Nicht gespeichert: SRAM voll.', 'Non salvato: SRAM piena.', 'Não salvo: a SRAM está cheia.'],
    'THEME': ['Tema', 'Theme', 'Thème', 'Design', 'Tema', 'Tema'],
    'LIGHT': ['Claro', 'Light', 'Clair', 'Hell', 'Chiaro', 'Claro'],
    'DARK': ['Oscuro', 'Dark', 'Sombre', 'Dunkel', 'Scuro', 'Escuro'],
    'NOT_OPENED': ['No se abre: ', 'Did not open: ', "Ne s'ouvre pas : ", 'Startet nicht: ', 'Non si apre: ',
                   'Não abre: '],
    'NO_CLOCK': ['Sin reloj', 'No clock', "Pas d'horloge", 'Keine Uhr', 'Nessun orologio', 'Sem relógio'],
    'ORDER': ['Orden', 'Order', 'Ordre', 'Reihenfolge', 'Ordine', 'Ordem'],
    'ORDER_CART': ['Tarjeta', 'Cart', 'Carte', 'Karte', 'Scheda', 'Cartucho'],
    'ORDER_AZ': ['A-Z', 'A-Z', 'A-Z', 'A-Z', 'A-Z', 'A-Z'],
    'BATTERY_TITLE': ['¿Pila agotada?', 'Flat battery?', 'Pile épuisée ?', 'Batterie leer?', 'Batteria scarica?',
                      'Bateria gasta?'],
    'BATTERY_1': ['La SRAM parece llena de datos', 'The SRAM looks full of random', 'La SRAM semble pleine de',
                  'Der SRAM scheint voller', 'La SRAM sembra piena di dati', 'A SRAM parece cheia de dados'],
    'BATTERY_2': ['al azar: las partidas pueden', 'data: saves may be lost when', 'données aléatoires : les',
                  'Zufallsdaten: Spielstände', 'casuali: i salvataggi possono', 'aleatórios: os saves podem'],
    'BATTERY_3': ['perderse al apagar la consola.', 'the console is switched off.', 'sauv. peuvent se perdre.',
                  'können verloren gehen.', 'perdersi spegnendo la console.', 'perder-se ao desligar.'],
    'OK_KEY': ['A: continuar', 'A: continue', 'A : continuer', 'A: weiter', 'A: continua', 'A: continuar'],
}


def c_string(text):
    out = ''
    for ch in text:
        code = ord(ch)
        if code > 0xFF:
            raise SystemExit(f'{text!r}: {ch!r} is not Latin-1')
        if 0x20 <= code < 0x7F and ch not in '"\\':
            out += ch
        else:
            out += f'\\x{code:02x}""'   # the "" stops a following hex digit from joining the escape
    return f'"{out}"'


def main():
    for k, v in TEXTS.items():
        assert len(v) == len(LANGS), k
    lines = ['// Generated by tools/build_lang.py: the loader\'s texts (Latin-1). Do not edit by hand.',
             '#include "lang.h"', '',
             f'const char *const lang_names[LANG_COUNT] = {{{", ".join(c_string(n) for n in NAMES)}}};', '',
             'const char *const lang_text[LANG_COUNT][T_COUNT] = {']
    for i, code in enumerate(LANGS):
        lines.append(f'    {{   // {code}')
        for k in TEXTS:
            lines.append(f'        {c_string(TEXTS[k][i])},')
        lines.append('    },')
    lines.append('};')
    OUT.write_text('\n'.join(lines) + '\n', encoding='ascii')
    header = ROOT / 'loader' / 'source' / 'lang.h'
    header.write_text(
        '// The loader\'s languages (texts in lang_data.c, generated by tools/build_lang.py).\n'
        '#pragma once\n\n'
        f'#define LANG_COUNT {len(LANGS)}\n'
        'enum {\n' + ''.join(f'    T_{k},\n' for k in TEXTS) + '    T_COUNT\n};\n\n'
        'extern const char *const lang_names[LANG_COUNT];\n'
        'extern const char *const lang_text[LANG_COUNT][T_COUNT];\n'
        'extern int lang;                        // the current language (index in lang_names)\n'
        '#define L(t) (lang_text[lang][T_##t])\n', encoding='ascii')
    print(f'{OUT.relative_to(ROOT)}: {len(LANGS)} languages, {len(TEXTS)} texts')


if __name__ == '__main__':
    main()
