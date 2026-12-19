"""Quake 1 entities → Jedi Academy multiplayer entities (NicJK MP runtime).

Every Quake class is either translated to a working JA entity, kept as a JA entity with the same name (func_door,
func_plat, …), turned into world geometry (func_wall/func_illusionary/func_episodegate as static brushes), or
dropped and listed in the report with the reason. Single-player-only classes (monsters, keys, level changes)
belong to the single-player campaign adapter, not to multiplayer builds; in MP builds they are reported as
'sp-only'."""
import math

# Quake item / weapon → JA MP class
ITEM_MAP = {
    'weapon_supershotgun': 'weapon_flechette',
    'weapon_nailgun': 'weapon_blaster',
    'weapon_supernailgun': 'weapon_repeater',
    'weapon_grenadelauncher': 'weapon_thermal',
    'weapon_rocketlauncher': 'weapon_rocket_launcher',
    'weapon_lightning': 'weapon_demp2',
    'item_shells': 'ammo_metallic_bolts',
    'item_spikes': 'ammo_blaster',
    'item_rockets': 'ammo_rockets',
    'item_cells': 'ammo_powercell',
    'item_health': 'item_medpak_instant',
    'item_armor1': 'item_shield_sm_instant',
    'item_armor2': 'item_shield_lrg_instant',
    'item_armorinv': 'item_shield_lrg_instant',
    'item_artifact_super_damage': 'item_force_boon',
    'item_artifact_invisibility': 'item_cloak',
    'item_artifact_invulnerability': 'item_force_enlighten_light',
    'item_artifact_envirosuit': 'item_shield',
    # mission packs
    'item_lava_spikes': 'ammo_blaster', 'item_plasma': 'ammo_powercell', 'item_multi_rockets': 'ammo_rockets',
    'weapon_laser_gun': 'weapon_bowcaster', 'weapon_proximity_gun': 'weapon_trip_mine', 'weapon_mjolnir': 'weapon_stun_baton',
    'item_artifact_wetsuit': 'item_shield', 'item_artifact_empathy_shields': 'item_ysalimari',
}

# Quake ambient → sound file in the Quake data (copied into the package under sound/q1/)
AMBIENT = {
    'ambient_drone': 'sound/ambience/drone6.wav',
    'ambient_comp_hum': 'sound/ambience/comp1.wav',
    'ambient_light_buzz': 'sound/ambience/fl_hum1.wav',
    'ambient_flouro_buzz': 'sound/ambience/buzz1.wav',
    'ambient_drip': 'sound/ambience/drip1.wav',
    'ambient_suck_wind': 'sound/ambience/suck1.wav',
    'ambient_swamp1': 'sound/ambience/swamp1.wav',
    'ambient_swamp2': 'sound/ambience/swamp2.wav',
    'ambient_thunder': 'sound/ambience/thunder1.wav',
    'ambient_water1': 'sound/ambience/water1.wav',
    'ambient_wind2': 'sound/ambience/wind2.wav',
}

SP_ONLY_PREFIX = ('monster_', 'item_key', 'item_sigil', 'trigger_changelevel', 'trigger_setskill', 'trigger_monsterjump',
                  'func_episodegate', 'func_bossgate', 'item_artifact_', 'trigger_counter', 'info_player_coop')

STATIC_BRUSH = ('func_wall', 'func_episodegate', 'func_bossgate', 'func_detail', 'func_detail_wall', 'func_group')
NONSOLID_BRUSH = ('func_illusionary', 'func_detail_illusionary')

# id1 QuakeC mover sounds by the "sounds" key: (move loop, stop) for doors and plats, the press sound for buttons,
# (activate, move loop, stop) for secret doors. Quake's move sounds have loop markers and loop while moving.
DOOR_SOUNDS = {1: ('doors/doormv1.wav', 'doors/drclos4.wav'), 2: ('doors/hydro1.wav', 'doors/hydro2.wav'),
               3: ('doors/stndr1.wav', 'doors/stndr2.wav'), 4: ('doors/ddoor1.wav', 'doors/ddoor2.wav')}
PLAT_SOUNDS = {0: ('plats/plat1.wav', 'plats/plat2.wav'), 1: ('plats/plat1.wav', 'plats/plat2.wav'),
               2: ('plats/medplat1.wav', 'plats/medplat2.wav')}
BUTTON_SOUNDS = {0: 'buttons/airbut1.wav', 1: 'buttons/switch21.wav', 2: 'buttons/switch02.wav', 3: 'buttons/switch04.wav'}
SECRET_SOUNDS = {1: ('doors/latch2.wav', 'doors/winch2.wav', 'doors/drclos4.wav'),
                 2: ('doors/airdoor1.wav', 'doors/airdoor2.wav', 'doors/airdoor2.wav'),
                 3: ('doors/basesec1.wav', 'doors/basesec2.wav', 'doors/basesec2.wav')}

KEEP = {'func_door', 'func_button', 'func_plat', 'func_train', 'trigger_multiple', 'trigger_once', 'trigger_hurt',
        'trigger_teleport', 'path_corner', 'info_player_deathmatch', 'info_player_start'}


def _f(e, k, d):
    try:
        return float(e.get(k, d))
    except ValueError:
        return float(d)


def movedir(angle):
    if angle == -1:
        return (0.0, 0.0, 1.0)
    if angle == -2:
        return (0.0, 0.0, -1.0)
    a = math.radians(angle)
    return (math.cos(a), math.sin(a), 0.0)


class EntityConverter:
    """mode 'mp' (NicJK / JA multiplayer)"""

    def __init__(self, mode='mp', light_scale=1.0, sound_prefix='sound/q1/'):
        self.mode = mode
        self.light_scale = light_scale
        self.sound_prefix = sound_prefix
        self.report = []        # (classname, result, note)
        self.sounds = set()     # Quake sound paths to copy

    def note(self, cls, result, why=''):
        self.report.append((cls, result, why))

    def convert(self, e, model_bounds=None):
        """returns (list of (keys dict, brush model index or None, brush mode)); brush mode: None, 'world',
        'nonsolid', 'entity'"""
        cls = e.get('classname', '').lower()
        model = e.get('model', '')
        mi = int(model[1:]) if model.startswith('*') else None
        k = {kk: v for kk, v in e.items() if kk not in ('model',)}
        k['classname'] = cls
        out = []

        if cls == 'worldspawn':
            w = {'classname': 'worldspawn'}
            if 'message' in e:
                w['message'] = e['message']
            w['_q1_wad'] = e.get('wad', '')
            out.append((w, 0, 'entity'))
            return out
        if cls.startswith('light'):
            out.append((self._light(e), None, None)); self.note(cls, 'light')
            return out
        if cls in ITEM_MAP:
            k2 = {'classname': ITEM_MAP[cls], 'origin': e.get('origin', '0 0 0')}
            if 'angle' in e: k2['angle'] = e['angle']
            out.append((k2, None, None)); self.note(cls, ITEM_MAP[cls])
            return out
        if cls in ('misc_explobox', 'misc_explobox2'):
            # the box is its own little BSP model (maps/b_explob.bsp); convert.py builds its brushes at the origin
            k2 = {'classname': 'func_breakable', 'health': '20', 'material': '11', 'splashDamage': '160',
                  'splashRadius': '160', '_q1_bmodel': 'maps/b_explob.bsp' if cls == 'misc_explobox' else 'maps/b_exbox2.bsp',
                  '_q1_origin': e.get('origin', '0 0 0')}
            out.append((k2, None, 'bmodel')); self.note(cls, 'func_breakable (exploding box)')
            return out
        if cls in AMBIENT:
            snd = AMBIENT[cls]; self.sounds.add(snd)
            out.append(({'classname': 'target_speaker', 'origin': e.get('origin', '0 0 0'),
                         'noise': self.sound_prefix + snd[len('sound/'):], 'spawnflags': '1'}, None, None))
            self.note(cls, 'target_speaker')
            return out
        if cls in STATIC_BRUSH and mi is not None:
            out.append((None, mi, 'world')); self.note(cls, 'world brushes')
            return out
        if cls in NONSOLID_BRUSH and mi is not None:
            out.append((None, mi, 'nonsolid')); self.note(cls, 'non-solid world brushes')
            return out
        if cls == 'info_intermission':
            k2 = {'classname': 'info_player_intermission', 'origin': e.get('origin', '0 0 0')}
            if 'mangle' in e:
                p, y, r = (e['mangle'].split() + ['0', '0', '0'])[:3]
                k2['angles'] = '%s %s %s' % (p, y, r)
            out.append((k2, None, None)); self.note(cls, 'info_player_intermission')
            return out
        if cls == 'info_teleport_destination':
            # QuakeC info_teleport_destination: origin + 27 up (the player's origin lands there)
            try:
                ox, oy, oz = [float(x) for x in e.get('origin', '0 0 0').split()[:3]]
            except ValueError:
                ox = oy = oz = 0.0
            k2 = {'classname': 'misc_teleporter_dest', 'origin': '%g %g %g' % (ox, oy, oz + 27)}
            for kk in ('targetname', 'angle', 'mangle'):
                if kk in e: k2['angle' if kk == 'mangle' else kk] = e[kk] if kk != 'mangle' else e[kk].split()[1]
            out.append((k2, None, None)); self.note(cls, 'misc_teleporter_dest')
            return out
        if cls in ('info_null', 'info_notnull'):
            out.append(({'classname': 'target_position', 'origin': e.get('origin', '0 0 0'),
                         **({'targetname': e['targetname']} if 'targetname' in e else {})}, None, None))
            self.note(cls, 'target_position')
            return out
        if cls == 'trigger_relay':
            k2 = {'classname': 'target_relay', 'origin': e.get('origin', '0 0 0')}
            for kk in ('targetname', 'target', 'killtarget', 'delay'):
                if kk in e: k2[kk] = e[kk]
            out.append((k2, None, None)); self.note(cls, 'target_relay')
            return out
        if cls == 'trigger_secret' and mi is not None:
            k2 = {'classname': 'trigger_once'}
            for kk in ('target', 'killtarget', 'message'):
                if kk in e: k2[kk] = e[kk]
            out.append((k2, mi, 'entity')); self.note(cls, 'trigger_once')
            return out
        if cls == 'trigger_push' and mi is not None:
            ang = _f(e, 'angle', 0)
            d = movedir(ang)
            lo, hi = model_bounds(mi)
            c = [(a + b) / 2 for a, b in zip(lo, hi)]
            tname = 'q1push_%d' % mi
            tp = [c[i] + d[i] * 256 for i in range(3)]
            spd = _f(e, 'speed', 1000) * 10 / 10
            k2 = {'classname': 'trigger_push', 'target': tname, 'spawnflags': str(4 | (0 if not (int(_f(e, 'spawnflags', 0)) & 1) else 0)),
                  'speed': '%g' % spd}
            if int(_f(e, 'spawnflags', 0)) & 1:
                k2['wait'] = '-1'
            out.append((k2, mi, 'entity'))
            out.append(({'classname': 'target_position', 'targetname': tname, 'origin': '%.1f %.1f %.1f' % tuple(tp)}, None, None))
            self.note(cls, 'trigger_push (linear)')
            return out
        if cls == 'func_door_secret' and mi is not None:
            # NicJK has Quake's secret door (g_mover.c SP_func_door_secret): sideways, then back, wait, return
            k2 = {'classname': 'func_door_secret', 'angle': e.get('angle', '0'), 'wait': e.get('wait', '5'),
                  'spawnflags': str(int(_f(e, 'spawnflags', 0)) & 31)}
            for kk in ('targetname', 'target', 'killtarget', 't_width', 't_length', 'dmg'):
                if kk in e:
                    k2[kk] = e[kk]
            snd = SECRET_SOUNDS.get(int(_f(e, 'sounds', 3)) or 3)
            if snd:
                for key, path in zip(('snd_use', 'snd_loop', 'snd_stop'), snd):
                    k2[key] = self._snd(path)
            out.append((k2, mi, 'entity')); self.note(cls, 'func_door_secret (NicJK)')
            return out
        if cls in ('func_door', 'func_button', 'func_plat', 'func_train') and mi is not None:
            k2 = dict(k)
            sf = int(_f(e, 'spawnflags', 0))
            snd_set = int(_f(e, 'sounds', 0))
            if cls == 'func_door':
                k2.setdefault('speed', '100'); k2.setdefault('wait', '3'); k2.setdefault('lip', '8')
                k2['spawnflags'] = str(sf & 1)            # START_OPEN only; key and link flags have no MP meaning
                k2['_q1_link'] = '0' if sf & 4 else '1'     # DOOR_DONT_LINK; touching doors are teamed (convert.py)
                for kk in ('sounds', 'message'):
                    k2.pop(kk, None)
                if snd_set in DOOR_SOUNDS:
                    k2['snd_loop'], k2['snd_stop'] = (self._snd(x) for x in DOOR_SOUNDS[snd_set])
            elif cls == 'func_button':
                k2.setdefault('speed', '40'); k2.setdefault('wait', '1'); k2.setdefault('lip', '4')
                k2.pop('sounds', None)
                k2['snd_start'] = self._snd(BUTTON_SOUNDS.get(snd_set, BUTTON_SOUNDS[0]))
            elif cls == 'func_plat':
                k2.setdefault('speed', '150')
                k2.pop('sounds', None)
                k2['q1plat'] = '1'          # NicJK: Quake plat (3 s at the top; a targeted plat starts at the top)
                if snd_set in PLAT_SOUNDS:
                    k2['snd_loop'], k2['snd_stop'] = (self._snd(x) for x in PLAT_SOUNDS[snd_set])
            elif cls == 'func_train':
                k2.setdefault('speed', '100')
                lo, _ = model_bounds(mi)
                k2['origin'] = '%g %g %g' % tuple(lo)       # Quake moves the train's mins corner along the path
                k2.pop('sounds', None)
            out.append((k2, mi, 'entity')); self.note(cls, cls)
            return out
        if cls in ('trigger_multiple', 'trigger_once', 'trigger_hurt', 'trigger_teleport') and mi is not None:
            k2 = dict(k)
            if cls == 'trigger_hurt':
                k2['dmg'] = e.get('dmg', '5')
            if cls == 'trigger_teleport':
                k2.pop('spawnflags', None)
            k2.pop('sounds', None)
            out.append((k2, mi, 'entity')); self.note(cls, cls)
            return out
        if cls in ('info_player_deathmatch', 'info_player_start', 'path_corner'):
            out.append((dict(k), None, None)); self.note(cls, cls)
            return out
        if cls == 'info_player_coop' and self.mode == 'mp':
            out.append(({'classname': 'info_player_deathmatch', 'origin': e.get('origin', '0 0 0'), 'angle': e.get('angle', '0')}, None, None))
            self.note(cls, 'info_player_deathmatch')
            return out
        if cls == 'info_player_team1':
            out.append(({'classname': 'team_CTF_redspawn', 'origin': e.get('origin'), 'angle': e.get('angle', '0')}, None, None)); self.note(cls, 'team_CTF_redspawn'); return out
        if cls == 'info_player_team2':
            out.append(({'classname': 'team_CTF_bluespawn', 'origin': e.get('origin'), 'angle': e.get('angle', '0')}, None, None)); self.note(cls, 'team_CTF_bluespawn'); return out
        if cls == 'item_flag_team1':
            out.append(({'classname': 'team_CTF_redflag', 'origin': e.get('origin')}, None, None)); self.note(cls, 'team_CTF_redflag'); return out
        if cls == 'item_flag_team2':
            out.append(({'classname': 'team_CTF_blueflag', 'origin': e.get('origin')}, None, None)); self.note(cls, 'team_CTF_blueflag'); return out
        if cls.startswith(SP_ONLY_PREFIX):
            if mi is not None and cls in ('func_episodegate', 'func_bossgate'):
                out.append((None, mi, 'world'))
            self.note(cls, 'sp-only', 'single-player campaign entity; not used in a multiplayer build')
            return out
        if mi is not None:
            out.append((None, mi, 'world')); self.note(cls, 'world brushes', 'no JA equivalent; kept as static geometry')
            return out
        self.note(cls, 'dropped', 'no JA multiplayer equivalent')
        return out

    def _snd(self, path):
        """a Quake sound (path under sound/) shipped in the package under sound/q1/"""
        self.sounds.add('sound/' + path)
        return self.sound_prefix + path

    def _light(self, e):
        k = {'classname': 'light', 'origin': e.get('origin', '0 0 0')}
        lv = _f(e, 'light', _f(e, '_light', 300))
        k['light'] = '%g' % (lv * self.light_scale)
        delay = int(_f(e, 'delay', 0))
        if delay == 0:
            k['spawnflags'] = '1'                       # linear falloff, like Quake's default
            k['fade'] = '%g' % _f(e, 'wait', 1)
        col = e.get('_color') or e.get('color')
        if col:
            try:
                c = [float(x) for x in col.split()[:3]]
                if max(c) > 1.0:
                    c = [x / 255.0 for x in c]
                k['_color'] = '%.3f %.3f %.3f' % tuple(c)
            except ValueError:
                pass
        if 'target' in e:
            k['target'] = e['target']
        # light styles: the lightmaps carry each Quake style in its own slot (lightimport), animated by the style
        # patterns in worldspawn (ls_N keys, convert.light_styles). A Quake light with a targetname is switchable
        # (Quake QuakeC: style 32+, on = 'm', off = 'a'); JA's light entity does the same with a targetname
        # (on = 'z', off = 'a'), START_OFF is spawnflag 1 in Quake and 4 in JA.
        st = int(_f(e, 'style', 0))
        if e.get('targetname') and st >= 32:
            k['targetname'] = e['targetname']
            k['style'] = str(st)
            if int(_f(e, 'spawnflags', 0)) & 1:
                k['spawnflags'] = str(int(k.get('spawnflags', '0')) | 4)
        if 'angle' in e and 'target' not in e and _f(e, 'angle', 0) != 0 and 'mangle' in e:
            pass
        return k
