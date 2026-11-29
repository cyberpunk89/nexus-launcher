"""The app's icons: Lucide (lucide.dev, ISC), from the bundled
assets/fonts/lucide.ttf — one consistent 2px-stroke outline set.

Codepoints come from lucide-static's font/codepoints.json; each entry notes the
Lucide name, so swapping one is a one-line change. Lucide has no brand logos
and no filled shapes, so the two marked `Nerd Font` keep their Material Design
glyph (U+F0000 plane) from assets/fonts/nerd-symbols.ttf, a subset of Symbols
Nerd Font (OFL) holding just those two.
"""

ICONS = {
    'home':           '\ue0f5',  # house
    'library':        '\ue54e',  # library-big
    'deals':          '\ue17f',  # tag
    'news':           '\ue348',  # newspaper
    'activity':       '\ue038',  # activity
    'proton':         '\ue1b4',  # zap
    'storage':        '\ue0ed',  # hard-drive
    'health':         '\ue36e',  # heart-pulse
    'system':         '\ue1bf',  # gauge
    'settings':       '\ue154',  # settings
    'plus':           '\ue13d',  # plus
    'search':         '\ue151',  # search
    'shelves':        '\ue4cf',  # gallery-horizontal-end
    'sparkles':       '\ue412',  # sparkles (smart shelves)
    'grid':           '\ue0ff',  # layout-grid
    'list':           '\ue106',  # list
    'play':           '\ue13c',  # play
    'pause':          '\ue12e',  # pause
    'more':           '\ue0b7',  # ellipsis-vertical
    'steam':          '\U000f04d3',  # md-steam (Nerd Font)
    'gamedb':         '\ue0ad',  # database (Game-db source mark)
    'folder':         '\ue0d7',  # folder
    'save':           '\ue14d',  # save
    'image':          '\ue0f6',  # image
    'shield':         '\ue1ff',  # shield-check
    'trash':          '\ue18e',  # trash-2
    'terminal':       '\ue20a',  # square-terminal
    'download':       '\ue0b2',  # download
    'copy':           '\ue09e',  # copy
    'stop':           '\ue083',  # circle-stop
    'wrench':         '\ue1b1',  # wrench
    'star':           '\U000f04ce',  # md-star, filled (Nerd Font)
    'star_outline':   '\ue176',  # star
    'gamepad':        '\ue0df',  # gamepad-2
    'tv':             '\ue195',  # tv
    'external':       '\ue0b9',  # external-link
    'palette':        '\ue1dd',  # palette
    'customise':      '\ue1c1',  # layout-dashboard
    'reset':          '\ue148',  # rotate-ccw
    'check':          '\ue06c',  # check
    'check_circle':   '\ue226',  # circle-check
    'warn':           '\ue193',  # triangle-alert
    'fail':           '\ue084',  # circle-x
    'info':           '\ue0f9',  # info
    'refresh':        '\ue145',  # refresh-cw
    'close':          '\ue1b2',  # x
    'clock':          '\ue087',  # clock
    'spinner':        '\ue10a',  # loader-circle
    'eye':            '\ue0ba',  # eye
    'eye_off':        '\ue0bb',  # eye-off
    'friends':        '\ue1a4',  # users (Steam friends)
    'chevron_left':   '\ue06e',  # chevron-left
    'chevron_right':  '\ue06f',  # chevron-right
    'chevron_down':   '\ue06d',  # chevron-down
    'arrow_left':     '\ue048',  # arrow-left
    'arrow_right':    '\ue049',  # arrow-right
    'arrow_up':       '\ue04a',  # arrow-up
    'arrow_down':     '\ue042',  # arrow-down
    'history':        '\ue1f5',  # history
    'calendar':       '\ue2b7',  # calendar-check
    'medal':          '\ue36f',  # medal
    'timer':          '\ue1e0',  # timer
    'trophy':         '\ue373',  # trophy
    'wine':           '\ue2f8',  # wine
    'log':            '\ue0cc',  # file-text
    'tune':           '\ue29a',  # sliders-horizontal
    'link':           '\ue102',  # link
    'puzzle':         '\ue29c',  # puzzle
    'chevron_up':     '\ue070',  # chevron-up
    'dice':           '\ue28b',  # dice-5
    'collection':     '\ue060',  # bookmark
    'pencil':         '\ue1f9',  # pencil
    'shield_alert':   '\ue1fe',  # shield-alert
    'cast':           '\ue066',  # cast
    'update':         '\ue07b',  # arrow-up-circle
    'battery':        '\ue053',  # battery
    'battery_low':    '\ue056',  # battery-low
    'battery_medium': '\ue057',  # battery-medium
    'battery_full':   '\ue055',  # battery-full
    'battery_charging': '\ue054',  # battery-charging
    'bell':           '\ue059',  # bell
    'magnet':         '\ue2b5',  # magnet
    'power':          '\ue140',  # power
    'log_out':        '\ue10e',  # log-out
    'moon':           '\ue11e',  # moon
    'restart':        '\ue149',  # rotate-cw
    'pin':            '\ue259',  # pin
    'pin_off':        '\ue2b6',  # pin-off
    'lock':           '\ue10b',  # lock
    'package':        '\ue129',  # package
    'snowflake':      '\ue165',  # snowflake
    'gift':           '\ue0e1',  # gift
}

# What a collection can wear (w-52), by Lucide name, which is what
# library.json stores. In the picker's order, six to a row, bookmark (the
# collection icon everywhere else) first.
COLLECTION_ICONS = {
    'bookmark':  '\ue060',
    'heart':     '\ue0f2',
    'star':      '\ue176',
    'trophy':    '\ue373',
    'gamepad-2': '\ue0df',
    'users':     '\ue1a4',
    'sofa':      '\ue2c4',
    'swords':    '\ue2b4',
    'crosshair': '\ue0ac',
    'rocket':    '\ue286',
    'ghost':     '\ue20e',
    'skull':     '\ue221',
    'castle':    '\ue3e0',
    'map':       '\ue110',
    'puzzle':    '\ue29c',
    'brain':     '\ue3c6',
    'flame':     '\ue0d2',
    'zap':       '\ue1b4',
    'car':       '\ue1d5',
    'music':     '\ue122',
    'hourglass': '\ue296',
    'coffee':    '\ue096',
    'moon':      '\ue11e',
    'baby':      '\ue2ce',
}

