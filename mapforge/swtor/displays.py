"""Keep a scrolling terminal legible without changing its source atlas or scroll speed."""
import re

# These MD3 materials are split across a number of overlapping quads. Project
# in model space so every fragment samples the same chart at the same point.
# Each tuple gives the horizontal vector, vertical scale and atlas row offset.
_PROJECTION = {
    'all_arch_imp_fort_holoc_6cbf_m': ('0 0.0084 0', -0.0021, 0.189),
    'all_item_tech_auction_h_1736_m': ('0.055 0 0', -0.010, 0.194),
    'all_item_tech_auction_h_74e4_m': ('0.055 0 0', -0.010, 0.194),
    'all_arch_imp_fort_hallw_a29b_m': ('0.005 0 0', -0.0025, 0.140),
    'item_furn_terminal_desk_ce68_m': ('0.014 0 0', -0.011, 0.645),
    'item_furn_terminal_wall_258f_m': ('0.023 0 0', -0.005, 0.420),
}
_PANEL = re.compile(
    r'terminal|compu|city_comp|_imp_comp|_pillar_com|server_sc|auction_h|tech_console|tech_library|'
    r'tech_wall_moni|tech_datapad|_imp_wallc|_tech_upgrade|vendor_bank|vendor_guild|_holoc_|'
    r'_fort_hallw|_desk_work|_table_plann|market_kiosk|tech_mission_t|_panel_suv|_room_br_')
_BLOCK = re.compile(r'^(textures/sw_[^\s]+)\s*\{.*?^\}', re.M | re.S)


def correct(source):
    """Only Studio single-stage additive displays. Preserve all unrelated shaders."""
    def panel(match):
        name = match[1].rsplit('/', 1)[-1]
        block = match[0]
        if not _PANEL.search(name) or block.count('{') != 2 or name.endswith('_tw'):
            return block
        if not all(token in block for token in ('tcMod scroll', 'blendFunc GL_ONE GL_ONE', 'rgbGen identity')):
            return block
        if 'alphaGen' in block or 'tcGen' in block or 'tcMod transform' in block:
            return block
        # Avoid accumulating full-bright copies of the picture on top of the lit panel.
        block = block.replace('blendFunc GL_ONE GL_ONE', 'blendFunc GL_SRC_ALPHA GL_ONE_MINUS_SRC_ALPHA')
        block = block.replace('rgbGen identity', 'rgbGen const ( 0.58 0.72 0.82 )\n\t\talphaGen const 0.84')
        if name in _PROJECTION:
            u, v, t = _PROJECTION[name]
            block = block.replace('tcMod scroll', f'tcGen vector ( {u} ) ( 0 0 {v} )\n'
                                  f'\t\ttcMod transform 1 0 0 1 0 {t}\n\t\ttcMod scroll')
        return re.sub(r'(?m)^[ \t]*glow[ \t]*\r*\n', '', block)
    return _BLOCK.sub(panel, source)
