// DevoGI experiment (branch devogi-experiment): bake_vertex_gi.cpp with DevoGI's light transport, so the cooked world
// gets DevoGI's bounce lighting in the same .tgi / .tgix files the renderer already reads.
//   bake_devogi_tworld <in.tworld> <gi_inputs.txt> <out.tgi> [rays 128] [tsky file] [debug raw out]
// DEVOGI_LOOK=devogi (default) or neutral; DEVOGI_BOUNCES (default 8).
// What is DevoGI's here (DevoJK by Devoted, GPLv2, codemp/rd-vulkan/devogi_core.cpp, master 26204bff):
//   - light bounced many times (DevoGI: r_devoGI_bounces 16 / liveBounces 24; here DEVOGI_BOUNCES), rays per bounce
//     falling as DevoGI's: all for the first, half for the next ones, a quarter after (runChain)
//   - no calibration gain: DevoGI composes bounce light at intensity 1 (our bake used 1.25 for its missing bounces)
//   - its wide ambient occlusion on all gathered light: gathers count hits nearer than aoDistance 256 units as
//     (1 - t / 256)^2, and the light is scaled by gi_ao_factor( ao ) = 1 - 0.21 * r_devoGI_ao * ( 1 - ao ), each bounce
//   - its colour bleeding: surface colours pushed from grey by r_devoGI_saturation 1.6, brightest channel capped at 0.9
//   - no fog and no 'transparent bounces' card limit (Cycles-only behaviour DevoGI does not have)
//   neutral: the same many-bounce transport with saturation 1 and no AO term (DevoGI's physics without its look).
// What stays ours: the scene (cooked world, detail level 0, cut-outs by their texture's solid share), the source's sky
// map and sun as the light (DevoGI would read a sky box and BSP lamps), receivers and the file format. Sun direct light
// and lamps stay live in the renderer, as for the normal bake; DevoGI's contact shadows are left out (the renderer
// already applies the meshes' own AO, .tao).
// Sky and bounce light per vertex and per placement of the cooked world -> maps/<name>.tgi
//   bake_vertex_gi <in.tworld> <gi_inputs.txt> <out.tgi> [rays 64] [tsky file] [debug raw out]
// What a surface receives apart from direct sun, in the source scene's own units (Cycles: irradiance / pi,
// scene-linear), from the source's own sky, sun and surface colours (tools/bake_gi_inputs.py):
//   S  sky light: cosine-weighted rays that leave the scene pick up the sky's radiance in their direction
//   B  bounce:    rays that hit a surface pick up what it reflects: its colour x (sun, if the sun reaches the hit
//                 point, + the sky light S at the hit point + the first bounce there, for a second bounce)
// Receivers:
//   per vertex    meshes placed exactly once (terrain, buildings: 59 % of all vertices), static opaque materials;
//                 each vertex samples a little way into its adjacent triangles, so that a corner vertex does not
//                 take the darkness of the corner for the whole wall
//   per placement every placement (props, foliage, repeated building parts): the mean over sample vertices,
//                 stored per unit of the renderer's facing factor h(n) = mix(0.5, 1.15, n.z / 2 + 0.5)
// Placements the sky-occlusion file marks as interior (>= 0.8) or that lie in a declared interior box are left to
// the interior lighting.
// Scene: one bounding volume hierarchy per mesh (detail level 0, light-blocking materials), one over the
// placements. Cut-out materials block a ray with the probability of their opaque share.
// File: "TGI1", version 1, vertex count, placement count, sun light RGB (3 floats); 4 bytes per vertex, 4 per placement:
//   r, g, b = 255 * sqrt(light / 2), a = 255 where baked. Light = S + B.
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <cstring>
#include <cmath>
#include <vector>
#include <string>
#include <algorithm>
#include <chrono>
#include <thread>
#include <atomic>
#include <unordered_map>

#pragma pack(push, 1)
struct Header { char magic[4]; uint32_t version, numMaterials, numMeshes, numSubmeshes, numInstances, numVerts, numIndexes; float f[16]; uint32_t reserved[4]; };
struct Material { char shader[64]; float tint[3]; uint32_t flags; };
struct Mesh { uint32_t firstVert, numVerts, firstIndex, numIndexes, numLods, lodFirstSub[3], lodNumSubs[3]; float center[3], radius; };
struct Submesh { uint32_t material, firstIndex, numIndexes, reserved; };
struct Instance { uint32_t mesh; float m[12], center[3], radius; };
struct Vertex { float xyz[3], normal[3], st[2]; };
#pragma pack(pop)

struct V3 { float x, y, z; };
static inline V3 operator-(V3 a, V3 b) { return { a.x - b.x, a.y - b.y, a.z - b.z }; }
static inline V3 operator+(V3 a, V3 b) { return { a.x + b.x, a.y + b.y, a.z + b.z }; }
static inline V3 operator*(V3 a, float s) { return { a.x * s, a.y * s, a.z * s }; }
static inline V3 operator*(V3 a, V3 b) { return { a.x * b.x, a.y * b.y, a.z * b.z }; }
static inline float dot(V3 a, V3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
static inline V3 cross(V3 a, V3 b) { return { a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x }; }
static inline V3 norm(V3 a) { const float l = std::sqrt(dot(a, a)); return l > 1e-20f ? a * (1.0f / l) : V3{ 0, 0, 1 }; }
static inline float comp(const V3 &a, int k) { return k == 0 ? a.x : k == 1 ? a.y : a.z; }

struct Tri { V3 a, e1, e2, n; uint32_t mat, v[3]; };			// mesh space; v: global vertex indices
struct Node { float lo[3], hi[3]; int left, right, first, count, axis; };

static std::vector<Tri> tris;				// all meshes
static std::vector<Node> nodes;				// all mesh hierarchies
static std::vector<int> order;
static std::vector<int> meshRoot;			// -1: nothing to hit
struct MatIn { V3 alb; float cov; int casts; };
static std::vector<MatIn> matIn;
// What a material's normal map keeps of the light its surface gets from all round ('nmkeep' lines of the inputs,
// tools/bake_gi_inputs.py). The source render shades every texel with its own tilted normal: the cosine is smaller
// on average, and Cycles damps the light on texels tilted towards it (its bump shadowing term), so a bumpy stone
// gets 3 - 10 % less than the same surface without the map. The baked light is for the plain surface; the factor
// is applied to what is written out.
static std::vector<float> matKeep;
// Texture maps by material (<inputs>.maps, tools/bake_gi_inputs.py): how solid a cutout material is at a point of its
// texture, and a material's colour there. Without a map the material's mean (the 'm' line) is used. A leaf card is
// then as solid as the part of the texture it shows, which on average is a good deal more than the whole texture's
// mean, and the ground throws back the colour it has where the ray lands (gravel or grass), not its tile's mean.
struct TexMap { int w, h; const uint8_t *a; const float *rgb; };
static std::vector<TexMap> texMaps;
static std::vector<uint8_t> texMapData;
struct Vertex;
static const Vertex *gVerts = NULL;
static inline void triUV(const struct Tri &t, float u, float v, float &s, float &tt);

static int build(int first, int count)
{
	Node n; n.left = n.right = -1; n.first = first; n.count = count; n.axis = 0;
	float clo[3] = { 1e30f, 1e30f, 1e30f }, chi[3] = { -1e30f, -1e30f, -1e30f };
	for (int k = 0; k < 3; k++) { n.lo[k] = 1e30f; n.hi[k] = -1e30f; }
	for (int i = first; i < first + count; i++) {
		const Tri &t = tris[order[i]];
		const V3 p[3] = { t.a, t.a + t.e1, t.a + t.e2 };
		float c[3] = { 0, 0, 0 };
		for (int j = 0; j < 3; j++)
			for (int k = 0; k < 3; k++) { const float v = comp(p[j], k); n.lo[k] = std::min(n.lo[k], v); n.hi[k] = std::max(n.hi[k], v); c[k] += v / 3.0f; }
		for (int k = 0; k < 3; k++) { clo[k] = std::min(clo[k], c[k]); chi[k] = std::max(chi[k], c[k]); }
	}
	const int idx = (int)nodes.size();
	nodes.push_back(n);
	if (count <= 4)
		return idx;
	int axis = 0;
	if (chi[1] - clo[1] > chi[axis] - clo[axis]) axis = 1;
	if (chi[2] - clo[2] > chi[axis] - clo[axis]) axis = 2;
	if (chi[axis] - clo[axis] < 1e-6f)
		return idx;
	const int mid = first + count / 2;
	std::nth_element(order.begin() + first, order.begin() + mid, order.begin() + first + count, [axis](int x, int y) {
		const Tri &tx = tris[x], &ty = tris[y];
		return comp(tx.a, axis) * 3 + comp(tx.e1, axis) + comp(tx.e2, axis) < comp(ty.a, axis) * 3 + comp(ty.e1, axis) + comp(ty.e2, axis); });
	const int l = build(first, mid - first);
	const int r = build(mid, first + count - mid);
	nodes[idx].left = l; nodes[idx].right = r; nodes[idx].count = 0; nodes[idx].axis = axis;
	return idx;
}

static inline uint32_t hash32(uint32_t x) { x ^= x >> 16; x *= 0x7feb352dU; x ^= x >> 15; x *= 0x846ca68bU; x ^= x >> 16; return x; }

static inline bool boxHit(const float *lo, const float *hi, const float *o, const float *inv, float tmax)
{
	float t0 = 0.0f, t1 = tmax;
	for (int k = 0; k < 3; k++) {
		float a = (lo[k] - o[k]) * inv[k], b = (hi[k] - o[k]) * inv[k];
		if (a > b) std::swap(a, b);
		t0 = std::max(t0, a); t1 = std::min(t1, b);
		if (t0 > t1) return false;
	}
	return true;
}

// closest hit inside one mesh; returns the triangle index or -1 and shortens tmax
// The source renderer (Cycles) lets a light ray cross only so many surfaces of see-through materials, whether or not
// the ray meets a leaf on them: the next one stops it (its 'transparent bounces' limit; 'cardlimit' in the inputs,
// GI_CARD_LIMIT in the environment, 0 = no limit). Under a tree's many leaf cards that makes the source's shade several
// times darker than the leaves alone would. The nearest crossings of a ray are kept here to apply the same rule.
static int cardLimit = 0;
// DevoGI transport (see the top of the file)
static int devoLook = 1;				// 1: DevoGI's look (saturation, AO), 0: neutral
static int devoBounces = 8;
static int devoRayShare = 2;			// rays of a later bounce in quarters of NR (DevoGI: 2 for bounces 2-3, then 1)
static float devoSat = 1.6f, devoAO = 1.6f, devoAODist = 256.0f;
static inline float devoAOFactor(float ao) { const float st = std::min(std::max(devoAO, 0.0f), 2.0f) * 0.21f; return std::max(0.0f, 1.0f - st * (1.0f - std::min(std::max(ao, 0.0f), 1.0f))); }
static std::vector<float> aoV, aoI, aoX;	// DevoGI's wide occlusion per receiver: 1 open .. 0 enclosed
static thread_local float passT[64];
static int cutoutOpaque = 0;		// diagnostics (GI_CUTOUT_OPAQUE): leaf cards stop every ray
static thread_local int passN = 0;
static inline void notePass(float t)
{
	if (cardLimit <= 0) return;
	if (passN < cardLimit) { passT[passN++] = t; return; }
	int far = 0;
	for (int k = 1; k < passN; k++) if (passT[k] > passT[far]) far = k;
	if (t < passT[far]) passT[far] = t;
}
// true when the ray has crossed its limit of cards before it gets as far as tEnd
static inline bool cardsStop(float tEnd)
{
	if (cardLimit <= 0 || passN < cardLimit) return false;
	for (int k = 0; k < passN; k++) if (passT[k] >= tEnd) return false;
	return true;
}

static int meshTrace(int root, V3 o, V3 d, float tmin, float &tmax, float &bu, float &bv, uint32_t seed, bool any)
{
	const float oo[3] = { o.x, o.y, o.z };
	const float dd[3] = { d.x, d.y, d.z };
	float inv[3];
	for (int k = 0; k < 3; k++) inv[k] = 1.0f / (std::fabs(dd[k]) > 1e-12f ? dd[k] : 1e-12f);
	int stack[96], sp = 0, best = -1;
	stack[sp++] = root;
	while (sp) {
		const Node &n = nodes[stack[--sp]];
		if (!boxHit(n.lo, n.hi, oo, inv, tmax))
			continue;
		if (n.count > 0) {
			for (int i = n.first; i < n.first + n.count; i++) {
				const int ti = order[i];
				const Tri &t = tris[ti];
				const V3 p = cross(d, t.e2);
				const float det = dot(t.e1, p);
				if (std::fabs(det) < 1e-14f) continue;
				const float id = 1.0f / det;
				const V3 s = o - t.a;
				const float u = dot(s, p) * id;
				if (u < 0.0f || u > 1.0f) continue;
				const V3 q = cross(s, t.e1);
				const float v = dot(d, q) * id;
				if (v < 0.0f || u + v > 1.0f) continue;
				const float tt = dot(t.e2, q) * id;
				if (tt <= tmin || tt >= tmax) continue;
				float cov = matIn[t.mat].cov;
				if (cutoutOpaque == 2 && (cov < 0.999f || (!texMaps.empty() && texMaps[t.mat].a))) {
					continue;			// diagnostics: leaf cards are not there at all
				} else if (cutoutOpaque) {
				} else if (!texMaps.empty() && texMaps[t.mat].a) {
					// the source draws these with hashed transparency: a ray passes with the chance the texture gives there
					const TexMap &tm = texMaps[t.mat];
					float ts, tv; triUV(t, u, v, ts, tv);
					int tx = (int)std::floor((ts - std::floor(ts)) * tm.w), ty = (int)std::floor((tv - std::floor(tv)) * tm.h);
					tx = std::min(std::max(tx, 0), tm.w - 1); ty = std::min(std::max(ty, 0), tm.h - 1);
					cov = tm.a[(size_t)ty * tm.w + tx] * (1.0f / 255.0f);
					if ((hash32(seed ^ (uint32_t)ti * 0x9e3779b9U ^ (uint32_t)(u * 65535.0f) * 0x85ebca6bU ^ ((uint32_t)(v * 65535.0f) << 16)) & 0xffff) * (1.0f / 65536.0f) >= cov) {
						notePass(tt);
						continue;
					}
				} else if (cov < 0.999f && (hash32(seed ^ (uint32_t)ti * 0x9e3779b9U) & 0xffff) * (1.0f / 65536.0f) >= cov) {
					notePass(tt);
					continue;				// through a gap between leaves
				}
				tmax = tt; best = ti; bu = u; bv = v;
				if (any) return best;
			}
		} else if (sp < 94) {
			if (dd[n.axis] > 0.0f) { stack[sp++] = n.right; stack[sp++] = n.left; }
			else { stack[sp++] = n.left; stack[sp++] = n.right; }
		}
	}
	return best;
}

struct Inst { int mesh; float R[9], t[3], Ri[9]; float lo[3], hi[3]; };
static std::vector<Inst> insts;				// all placements (index = placement index)
struct TNode { float lo[3], hi[3]; int left, right, inst, axis; };
static std::vector<TNode> tnodes;
static std::vector<int> torder;

static int tbuild(int first, int count)
{
	TNode n; n.left = n.right = -1; n.inst = -1; n.axis = 0;
	float clo[3] = { 1e30f, 1e30f, 1e30f }, chi[3] = { -1e30f, -1e30f, -1e30f };
	for (int k = 0; k < 3; k++) { n.lo[k] = 1e30f; n.hi[k] = -1e30f; }
	for (int i = first; i < first + count; i++) {
		const Inst &in = insts[torder[i]];
		for (int k = 0; k < 3; k++) {
			n.lo[k] = std::min(n.lo[k], in.lo[k]); n.hi[k] = std::max(n.hi[k], in.hi[k]);
			const float c = (in.lo[k] + in.hi[k]) * 0.5f; clo[k] = std::min(clo[k], c); chi[k] = std::max(chi[k], c);
		}
	}
	const int idx = (int)tnodes.size();
	tnodes.push_back(n);
	if (count == 1) { tnodes[idx].inst = torder[first]; return idx; }
	int axis = 0;
	if (chi[1] - clo[1] > chi[axis] - clo[axis]) axis = 1;
	if (chi[2] - clo[2] > chi[axis] - clo[axis]) axis = 2;
	const int mid = first + count / 2;
	std::nth_element(torder.begin() + first, torder.begin() + mid, torder.begin() + first + count, [axis](int x, int y) {
		return insts[x].lo[axis] + insts[x].hi[axis] < insts[y].lo[axis] + insts[y].hi[axis]; });
	const int l = tbuild(first, mid - first);
	const int r = tbuild(mid, first + count - mid);
	tnodes[idx].left = l; tnodes[idx].right = r; tnodes[idx].axis = axis;
	return idx;
}

static inline V3 mulR(const float *R, V3 v) { return { R[0] * v.x + R[1] * v.y + R[2] * v.z, R[3] * v.x + R[4] * v.y + R[5] * v.z, R[6] * v.x + R[7] * v.y + R[8] * v.z }; }
static inline V3 mulRT(const float *R, V3 v) { return { R[0] * v.x + R[3] * v.y + R[6] * v.z, R[1] * v.x + R[4] * v.y + R[7] * v.z, R[2] * v.x + R[5] * v.y + R[8] * v.z }; }

struct Hit { int inst, tri; float t, u, v; };

static bool sceneTrace(V3 o, V3 d, float tmax, Hit &h, uint32_t seed, bool any)
{
	const float oo[3] = { o.x, o.y, o.z };
	const float dd[3] = { d.x, d.y, d.z };
	float inv[3];
	for (int k = 0; k < 3; k++) inv[k] = 1.0f / (std::fabs(dd[k]) > 1e-12f ? dd[k] : 1e-12f);
	int stack[96], sp = 0;
	h.inst = -1; h.t = tmax;
	passN = 0;
	stack[sp++] = 0;
	while (sp) {
		const TNode &n = tnodes[stack[--sp]];
		if (!boxHit(n.lo, n.hi, oo, inv, h.t))
			continue;
		if (n.inst >= 0) {
			const Inst &in = insts[n.inst];
			const V3 ol = mulR(in.Ri, V3{ o.x - in.t[0], o.y - in.t[1], o.z - in.t[2] });
			const V3 dl = mulR(in.Ri, d);
			float t = h.t, u = 0, v = 0;
			const int ti = meshTrace(meshRoot[in.mesh], ol, dl, 0.02f, t, u, v, seed, any);
			if (ti >= 0) {
				h.inst = n.inst; h.tri = ti; h.t = t; h.u = u; h.v = v;
				if (any) return true;
			}
		} else if (sp < 94) {
			if (dd[n.axis] > 0.0f) { stack[sp++] = n.right; stack[sp++] = n.left; }
			else { stack[sp++] = n.left; stack[sp++] = n.right; }
		}
	}
	// too many cards crossed on the way: the ray ends there and carries no light (inst -2: stopped, nothing to shade)
	if (cardsStop(h.t)) { h.inst = -2; return true; }
	return h.inst >= 0;
}

static V3 sunDir, sunE;
static std::vector<float> interiorBoxes;	// 6 floats each: placements with their centre inside keep the interior lighting
static float bounceGain = 1.0f;		// factor on the first bounce, see tools/bake_gi_inputs.py
static float bounceGain2 = -1.0f;	// factor on the second bounce (stands in for all later ones); < 0: the same as the first
// what the glossy layer of the source's material model keeps from the diffuse layer, by sqrt( 1 - cos ) in 9 steps from
// 0 to 0.96 (measured in Blender, tools/bake_gi_inputs.py): light leaving a surface at a glancing angle is weaker
static float diffLoss[9] = { 0, 0, 0, 0, 0, 0, 0, 0, 0 };
static inline float hitKeep(float mu) {
	const float a = std::min(8.0f, std::max(0.0f, std::sqrt(std::max(1.0f - mu, 0.0f)) * (8.0f / 0.96f)));
	const int a0 = std::min((int)a, 7);
	return 1.0f - (diffLoss[a0] + (diffLoss[a0 + 1] - diffLoss[a0]) * (a - (float)a0));
}
static float skySH[9][3];
static std::vector<float> skyMap; static int skyW = 0, skyH = 0;		// radiance by direction (rows: elevation -90 .. 90)
static bool whiteSky = false;			// diagnostics (GI_WHITE_SKY): a sky of radiance 1 everywhere, so the sky part is how much sky a point sees
static inline V3 skyRadiance(V3 w)
{
	if (whiteSky) return V3{ 1, 1, 1 };
	if (skyW) {
		// the source world as its light rays see it, the part below the horizon included: a ray that leaves the map
		// downwards meets it in the source render too
		const float az = std::atan2(w.y, w.x), el = std::asin(std::max(-1.0f, std::min(1.0f, w.z)));
		float fx = (az + 3.14159265f) / 6.2831853f * skyW - 0.5f, fy = (el + 1.5707963f) / 3.14159265f * skyH - 0.5f;
		fy = std::max(0.0f, std::min((float)skyH - 1.001f, fy));
		const int y0 = (int)fy, x0 = (int)std::floor(fx); const float ty = fy - y0, tx = fx - x0;
		V3 r = { 0, 0, 0 };
		for (int j = 0; j < 2; j++) for (int i = 0; i < 2; i++) {
			const int xx = ((x0 + i) % skyW + skyW) % skyW, yy = y0 + j;
			const float wgt = (i ? tx : 1.0f - tx) * (j ? ty : 1.0f - ty);
			const float *p = &skyMap[((size_t)yy * skyW + xx) * 3];
			r.x += p[0] * wgt; r.y += p[1] * wgt; r.z += p[2] * wgt;
		}
		return r;
	}
	float k = 1.0f;
	if (w.z < 0.0f) { w.z = 0.0f; w = norm(w); k = 0.3f; }		// below the horizon and nothing hit: the map's edge
	const float Y[9] = { 0.282095f, 0.488603f * w.y, 0.488603f * w.z, 0.488603f * w.x, 1.092548f * w.x * w.y, 1.092548f * w.y * w.z,
		0.315392f * (3.0f * w.z * w.z - 1.0f), 1.092548f * w.x * w.z, 0.546274f * (w.x * w.x - w.y * w.y) };
	V3 r = { 0, 0, 0 };
	for (int i = 0; i < 9; i++) { r.x += skySH[i][0] * Y[i]; r.y += skySH[i][1] * Y[i]; r.z += skySH[i][2] * Y[i]; }
	return V3{ std::max(r.x, 0.0f), std::max(r.y, 0.0f), std::max(r.z, 0.0f) } * k;
}
static inline float facing(V3 n) { return 0.5f + 0.65f * (n.z * 0.5f + 0.5f); }		// the renderer's hemisphere factor

static Header H;
static std::vector<Material> mats; static std::vector<Mesh> meshes; static std::vector<Submesh> subs;
static std::vector<Instance> finst; static std::vector<Vertex> verts; static std::vector<uint32_t> idx;
static inline void triUV(const Tri &t, float u, float v, float &s, float &tt) {
	const Vertex &a = gVerts[t.v[0]], &b = gVerts[t.v[1]], &c = gVerts[t.v[2]];
	const float w = 1.0f - u - v;
	s = a.st[0] * w + b.st[0] * u + c.st[0] * v; tt = a.st[1] * w + b.st[1] * u + c.st[1] * v;
}
static std::vector<int> placements;				// per mesh
static std::vector<uint8_t> instValid;			// placement lit by this bake (not interior)
static std::vector<uint8_t> vertBaked;			// vertex has its own value
static std::vector<V3> vS, vB, vB2;				// per vertex
static std::vector<V3> iS, iB, iB2;				// per placement, per unit of facing()
static std::vector<V3> dirs;
static int NR = 64;
static const float FAR_T = 60000.0f;

static inline bool staticOpaque(uint32_t fl) { return !(fl & 1) && ((fl >> 1) & 7) == 0; }

// light at a hit point: pass 2 uses the sky light there (and the sun), pass 3 the first bounce there
// Repeated meshes: every placement has its own light per vertex (xS / xB / xB2 from instBase[placement] on, in the
// mesh's vertex order); -1 = the placement has only its one value.
static std::vector<long long> instBase;
static std::vector<V3> xS, xB, xB2;
static std::vector<uint8_t> xBaked;

static V3 hitLight(const Hit &h, V3 o, V3 d, int pass, uint32_t seed)
{
	const Inst &in = insts[h.inst];
	const Tri &t = tris[h.tri];
	V3 nq = norm(mulRT(in.Ri, t.n));
	if (dot(nq, d) > 0.0f) nq = nq * -1.0f;
	V3 alb = matIn[t.mat].alb;
	if (!texMaps.empty() && texMaps[t.mat].rgb) {
		const TexMap &tm = texMaps[t.mat];
		float ts, tv; triUV(t, h.u, h.v, ts, tv);
		int tx = (int)std::floor((ts - std::floor(ts)) * tm.w), ty = (int)std::floor((tv - std::floor(tv)) * tm.h);
		tx = std::min(std::max(tx, 0), tm.w - 1); ty = std::min(std::max(ty, 0), tm.h - 1);
		const float *c = tm.rgb + ((size_t)ty * tm.w + tx) * 3;
		alb = { c[0], c[1], c[2] };
	}
	const std::vector<V3> &pv = pass == 2 ? vS : vB, &pi = pass == 2 ? iS : iB;
	V3 e = { 0, 0, 0 };
	if (instValid[h.inst]) {
		const long long xb = instBase[h.inst];
		if (xb >= 0) {
			const std::vector<V3> &px = pass == 2 ? xS : xB;
			const uint32_t fv = meshes[in.mesh].firstVert;
			const size_t a = (size_t)xb + (t.v[0] - fv), b = (size_t)xb + (t.v[1] - fv), c = (size_t)xb + (t.v[2] - fv);
			if (xBaked[a] && xBaked[b] && xBaked[c])
				e = px[a] * (1.0f - h.u - h.v) + px[b] * h.u + px[c] * h.v;
			else
				e = pi[h.inst] * facing(nq);
		} else if (vertBaked[t.v[0]] && vertBaked[t.v[1]] && vertBaked[t.v[2]])
			e = pv[t.v[0]] * (1.0f - h.u - h.v) + pv[t.v[1]] * h.u + pv[t.v[2]] * h.v;
		else
			e = pi[h.inst] * facing(nq);
	}
	if (pass == 2) {
		const float c = dot(nq, sunDir);
		if (c > 0.0f) {
			const V3 q = o + d * h.t + nq * 1.5f;
			Hit sh;
			if (!sceneTrace(q, sunDir, FAR_T, sh, seed * 31u + 7u, true))
				e = e + sunE * c;
		}
	}
	return alb * e * hitKeep(-dot(nq, d));
}

// The source scene's height fog (a box of thin scattering haze over the whole map, 'fog' in the inputs): density at
// height 0 and its fall-off per unit, the colour it scatters with, the box. A ray to the sky loses exp( -depth ) of
// the sky's light on the way (the source counts that in its direct light), and the fog along it throws the same
// share of the sun's and sky's light around it back along the ray (the source counts that as indirect light).
static bool fogOn = false;
static float fogA = 0.0f, fogK = 0.0f, fogBox[6];
static V3 fogColor = { 1, 1, 1 }, fogSource = { 0, 0, 0 };		// fogSource: what a fog particle sends on in every direction, per unit of depth
static inline float fogDepth(V3 o, V3 d)
{
	float sMax = 1e30f;
	const float oo[3] = { o.x, o.y, o.z }, dd[3] = { d.x, d.y, d.z };
	for (int k = 0; k < 3; k++) {
		if (oo[k] < fogBox[k] || oo[k] > fogBox[k + 3]) return 0.0f;		// outside the box: none (the map lies inside)
		if (dd[k] > 1e-9f) sMax = std::min(sMax, (fogBox[k + 3] - oo[k]) / dd[k]);
		else if (dd[k] < -1e-9f) sMax = std::min(sMax, (fogBox[k] - oo[k]) / dd[k]);
	}
	const float a0 = fogA * std::exp(-fogK * o.z), q = fogK * d.z * sMax;
	return std::fabs(q) < 1e-4f ? a0 * sMax : a0 * sMax * (1.0f - std::exp(-q)) / q;
}
static thread_local V3 *probeSplit = NULL;		// GI_PROBE: the sky light by the ray's height (below the horizon, to 15, to 45, above)
// one sample point: rays i0 .. i1 of the direction set; adds to s (sky) or b (bounce) depending on the pass
static thread_local float *gOcc = NULL;		// DevoGI: adds the occlusion of each hit nearer than devoAODist
static void gather(V3 o, V3 n, uint32_t seed, int i0, int i1, int pass, V3 &acc)
{
	const V3 up = std::fabs(n.z) < 0.9f ? V3{ 0, 0, 1 } : V3{ 1, 0, 0 };
	const V3 t = norm(cross(up, n));
	const V3 b = cross(n, t);
	const float ang = 6.2831853f * (hash32(seed) & 0xffff) * (1.0f / 65536.0f);
	const float ca = std::cos(ang), sa = std::sin(ang);
	for (int i = i0; i < i1; i++) {
		const V3 &dr = dirs[i % NR];
		const float dx = dr.x * ca - dr.y * sa, dy = dr.x * sa + dr.y * ca;
		const V3 d = t * dx + b * dy + n * dr.z;
		Hit h;
		const uint32_t rs = hash32(seed + (uint32_t)i * 7919u);
		if (sceneTrace(o, d, FAR_T, h, rs, false)) {
			if (gOcc && h.t < devoAODist) { const float f = 1.0f - h.t / devoAODist; *gOcc += f * f; }
			if (pass >= 2 && h.inst >= 0)
				acc = acc + hitLight(h, o, d, pass, rs);
		} else if (pass == 1) {
			const V3 L = fogOn ? skyRadiance(d) * std::exp(-fogDepth(o, d)) : skyRadiance(d);
			acc = acc + L;
			if (probeSplit) { V3 &q = probeSplit[d.z < 0.0f ? 0 : d.z < 0.2588f ? 1 : d.z < 0.7071f ? 2 : 3]; q = q + L; }
		} else if (pass == 2 && fogOn) {
			acc = acc + fogSource * (1.0f - std::exp(-fogDepth(o, d)));
		}
	}
}

// diagnostics (environment): GI_REGION="x y z radius" bakes only the placements around a point, GI_PASSES=1 or 2 stops
// after the sky pass or the first bounce
static float regionC[3], regionR = 0.0f;
// where a vertex's light is sampled: moved towards the centres of its triangles by samplePull of the way and lifted
// off the surface by sampleLift units (GI_PULL, GI_LIFT in the environment)
static float samplePull = 0.2f, sampleLift = 1.5f;
// share of a vertex's light taken from its neighbours along edges after the bake (GI_SMOOTH): hides the grain of 64 rays
static float smoothShare = 0.4f;
// cutout meshes under this radius (units) block no light (GI_SMALL_CUTOUT). 0: every plant blocks, as in the source;
// leaving out those under 80 units let 3 % more sky light in on average and 7 % next to bushes
static float smallCutout = 0.0f;
static int maxPass = 3;
static std::atomic<int> nextInst;
static std::atomic<long long> rayCount;

static void worker(int pass)
{
	std::vector<V3> cen; std::vector<uint8_t> cnt;
	for (;;) {
		const int ii = nextInst.fetch_add(1);
		if (ii >= (int)H.numInstances) break;
		if (!instValid[ii]) continue;
		const Inst &in = insts[ii];
		const Mesh &m = meshes[in.mesh];
		if (regionR > 0.0f) {		// diagnostics: only the placements around one point
			const float dx = finst[ii].center[0] - regionC[0], dy = finst[ii].center[1] - regionC[1], dz = finst[ii].center[2] - regionC[2];
			if (dx * dx + dy * dy + dz * dz > regionR * regionR) continue;
		}
		long long rays = 0;
		// ---- the placement's own value: sample vertices of detail level 0
		{
			V3 acc = { 0, 0, 0 }; float hsum = 0.0f; float occ = 0.0f; long long occRays = 0;
			std::vector<uint32_t> cand;
			for (uint32_t s = m.lodFirstSub[0]; s < m.lodFirstSub[0] + m.lodNumSubs[0]; s++) {
				const Submesh &sb = subs[s];
				if (mats[sb.material].flags & 1) continue;
				const uint32_t step = std::max(1u, sb.numIndexes / 12u);
				for (uint32_t k = 0; k < sb.numIndexes; k += step) cand.push_back(idx[m.firstIndex + sb.firstIndex + k]);
			}
			const int ns = (int)std::min<size_t>(cand.size(), 36);
			const int per = std::max(8, NR / 2);
			for (int c = 0; c < ns; c++) {
				const uint32_t vi = m.firstVert + cand[(size_t)c * cand.size() / ns];
				const Vertex &v = verts[vi];
				V3 n = { v.normal[0], v.normal[1], v.normal[2] };
				if (dot(n, n) < 1e-8f) continue;
				n = norm(mulRT(in.Ri, n));
				const V3 pl = { v.xyz[0], v.xyz[1], v.xyz[2] };
				const V3 p = mulR(in.R, pl) + V3{ in.t[0], in.t[1], in.t[2] };
				V3 a = { 0, 0, 0 };
				gOcc = pass == 1 ? &occ : NULL; occRays += per;
				gather(p + n * 2.0f, n, vi * 2654435761u + (uint32_t)ii, 0, per, pass, a);
				gOcc = NULL;
				acc = acc + a * (1.0f / per); hsum += facing(n); rays += per;
			}
			if (hsum > 0.0f) {
				const V3 r = acc * (1.0f / hsum);
				(pass == 1 ? iS : pass == 2 ? iB : iB2)[ii] = r;
				if (pass == 1 && occRays) aoI[ii] = 1.0f - occ / occRays;
			}
		}
		// ---- per vertex: meshes placed once, and every placement of a repeated mesh
		const long long xb = instBase[ii];
		if (placements[in.mesh] == 1 || xb >= 0) {
			cen.assign((size_t)m.numVerts * 4, V3{ 0, 0, 0 }); cnt.assign(m.numVerts, 0);
			for (uint32_t l = 0; l < m.numLods && l < 3; l++)
				for (uint32_t s = m.lodFirstSub[l]; s < m.lodFirstSub[l] + m.lodNumSubs[l]; s++) {
					const Submesh &sb = subs[s];
					if (!staticOpaque(mats[sb.material].flags)) continue;
					for (uint32_t k = 0; k + 2 < sb.numIndexes; k += 3) {
						uint32_t i3[3];
						for (int j = 0; j < 3; j++) i3[j] = idx[m.firstIndex + sb.firstIndex + k + j];
						if (i3[0] >= m.numVerts || i3[1] >= m.numVerts || i3[2] >= m.numVerts) continue;
						V3 c = { 0, 0, 0 };
						for (int j = 0; j < 3; j++) { const Vertex &v = verts[m.firstVert + i3[j]]; c = c + V3{ v.xyz[0], v.xyz[1], v.xyz[2] } * (1.0f / 3.0f); }
						for (int j = 0; j < 3; j++)
							if (cnt[i3[j]] < 4) { cen[(size_t)i3[j] * 4 + cnt[i3[j]]] = c; cnt[i3[j]]++; }
					}
				}
			V3 *out = xb >= 0 ? &(pass == 1 ? xS : pass == 2 ? xB : xB2)[(size_t)xb] : &(pass == 1 ? vS : pass == 2 ? vB : vB2)[m.firstVert];
			const int nr = pass == 3 ? std::max(16, NR * devoRayShare / 4) : NR;
			for (uint32_t j = 0; j < m.numVerts; j++) {
				if (!cnt[j]) continue;
				const uint32_t vi = m.firstVert + j;
				const Vertex &v = verts[vi];
				V3 n = { v.normal[0], v.normal[1], v.normal[2] };
				if (dot(n, n) < 1e-8f) continue;
				n = norm(mulRT(in.Ri, n));
				const V3 pl = { v.xyz[0], v.xyz[1], v.xyz[2] };
				V3 acc = { 0, 0, 0 }; float occ = 0.0f;
				gOcc = pass == 1 ? &occ : NULL;
				for (int c = 0; c < cnt[j]; c++) {
					const V3 sl = pl + (cen[(size_t)j * 4 + c] - pl) * samplePull;
					const V3 p = mulR(in.R, sl) + V3{ in.t[0], in.t[1], in.t[2] } + n * sampleLift;
					gather(p, n, vi * 2654435761u + (uint32_t)c * 97u + (xb >= 0 ? (uint32_t)ii * 40503u : 0u), nr * c / cnt[j], nr * (c + 1) / cnt[j], pass, acc);
				}
				gOcc = NULL;
				out[j] = acc * (1.0f / nr);
				if (pass == 1) (xb >= 0 ? aoX[(size_t)xb + j] : aoV[vi]) = 1.0f - occ / nr;
				if (pass == 1) { if (xb >= 0) xBaked[(size_t)xb + j] = 1; else vertBaked[vi] = 1; }
				rays += nr;
			}
		}
		rayCount += rays;
	}
}

static void runPass(int pass, int threads)
{
	nextInst = 0;
	std::vector<std::thread> th;
	for (int i = 0; i < threads; i++) th.emplace_back(worker, pass);
	for (auto &t : th) t.join();
}

int main(int argc, char **argv)
{
	if (argc < 4) { std::printf("usage: bake_vertex_gi <in.tworld> <gi_inputs.txt> <out.tgi> [rays] [tsky] [debug raw or -] [0 = no per-placement vertex light]\n"); return 1; }
	NR = argc > 4 ? std::atoi(argv[4]) : 128;
	const bool perPlacement = !(argc > 7 && argv[7][0] == '0');		// repeated meshes: light per vertex of every placement
	const auto t0 = std::chrono::steady_clock::now();
	auto secs = [&]() { return std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count(); };
	FILE *f = std::fopen(argv[1], "rb");
	if (!f) { std::printf("cannot open %s\n", argv[1]); return 1; }
	if (std::fread(&H, sizeof(H), 1, f) != 1 || std::memcmp(H.magic, "TWLD", 4)) { std::printf("not a cooked world\n"); return 1; }
	mats.resize(H.numMaterials); meshes.resize(H.numMeshes); subs.resize(H.numSubmeshes); finst.resize(H.numInstances); verts.resize(H.numVerts); idx.resize(H.numIndexes);
	bool ok = std::fread(mats.data(), sizeof(Material), mats.size(), f) == mats.size()
		&& std::fread(meshes.data(), sizeof(Mesh), meshes.size(), f) == meshes.size()
		&& std::fread(subs.data(), sizeof(Submesh), subs.size(), f) == subs.size()
		&& std::fread(finst.data(), sizeof(Instance), finst.size(), f) == finst.size()
		&& std::fread(verts.data(), sizeof(Vertex), verts.size(), f) == verts.size()
		&& std::fread(idx.data(), 4, idx.size(), f) == idx.size();
	std::fclose(f);
	if (!ok) { std::printf("short read\n"); return 1; }

	// inputs
	matIn.assign(H.numMaterials, MatIn{ V3{ 0.3f, 0.3f, 0.3f }, 1.0f, 1 });
	matKeep.assign(H.numMaterials, 1.0f);
	{
		FILE *g = std::fopen(argv[2], "r");
		if (!g) { std::printf("cannot open %s\n", argv[2]); return 1; }
		char tag[16]; size_t mi = 0;
		while (std::fscanf(g, "%15s", tag) == 1) {
			if (!std::strcmp(tag, "sun")) { if (std::fscanf(g, "%f %f %f %f %f %f", &sunDir.x, &sunDir.y, &sunDir.z, &sunE.x, &sunE.y, &sunE.z) != 6) return 1; }
			else if (!std::strcmp(tag, "sky")) { for (int i = 0; i < 9; i++) for (int c = 0; c < 3; c++) if (std::fscanf(g, "%f", &skySH[i][c]) != 1) return 1; }
			else if (!std::strcmp(tag, "bouncegain")) { if (std::fscanf(g, "%f", &bounceGain) != 1) return 1; }
			else if (!std::strcmp(tag, "bouncegain2")) { if (std::fscanf(g, "%f", &bounceGain2) != 1) return 1; }
			else if (!std::strcmp(tag, "fog")) {
				if (std::fscanf(g, "%f %f %f %f %f", &fogA, &fogK, &fogColor.x, &fogColor.y, &fogColor.z) != 5) return 1;
				for (int k = 0; k < 6; k++) if (std::fscanf(g, "%f", &fogBox[k]) != 1) return 1;
				fogOn = fogA > 0.0f && !std::getenv("GI_NO_FOG");
			}
			else if (!std::strcmp(tag, "cardlimit")) { if (std::fscanf(g, "%d", &cardLimit) != 1) return 1; cardLimit = std::min(std::max(cardLimit, 0), 64); }
			else if (!std::strcmp(tag, "diffloss")) { for (int k = 0; k < 9; k++) if (std::fscanf(g, "%f", &diffLoss[k]) != 1) return 1; }
			else if (!std::strcmp(tag, "interior")) { float b6[6]; for (float &v : b6) if (std::fscanf(g, "%f", &v) != 1) return 1; for (float v : b6) interiorBoxes.push_back(v); }
			else if (!std::strcmp(tag, "skymap")) {
				if (std::fscanf(g, "%d %d", &skyW, &skyH) != 2) return 1;
				skyMap.resize((size_t)skyW * skyH * 3);
				for (float &v : skyMap) if (std::fscanf(g, "%f", &v) != 1) return 1;
			}
			else if (!std::strcmp(tag, "nmkeep")) {
				int k = -1; float v = 1.0f; if (std::fscanf(g, "%d %f", &k, &v) != 2) return 1;
				if (k >= 0 && (size_t)k < matKeep.size() && !std::getenv("GI_NO_NMKEEP")) matKeep[k] = v;
			}
			else if (!std::strcmp(tag, "m")) {
				MatIn m; if (std::fscanf(g, "%f %f %f %f %d", &m.alb.x, &m.alb.y, &m.alb.z, &m.cov, &m.casts) != 5) return 1;
				if (mi < matIn.size()) matIn[mi++] = m;
			}
		}
		std::fclose(g);
		if (mi != matIn.size()) { std::printf("inputs list %zu materials, the world has %zu\n", mi, matIn.size()); return 1; }
		sunDir = norm(sunDir);
		if (fogOn) {
			// what the fog sends on: the sun's light (irradiance / 4 pi = sunE / 4, sunE being irradiance over pi) and
			// the sky's mean radiance over all directions, times the fog's colour
			V3 mean = { 0, 0, 0 }; double wsum = 0.0;
			if (skyW) {
				for (int y = 0; y < skyH; y++) {
					const float w = std::cos(((y + 0.5f) / skyH - 0.5f) * 3.14159265f);
					for (int x = 0; x < skyW; x++) { const float *q = &skyMap[((size_t)y * skyW + x) * 3]; mean = mean + V3{ q[0], q[1], q[2] } * w; wsum += w; }
				}
				mean = mean * (float)(1.0 / wsum);
			}
			fogSource = fogColor * (sunE * 0.25f + mean);
			std::printf("fog: depth straight up from height 0 %.4f, towards the sun %.4f; sends on %.3f %.3f %.3f per unit of depth\n",
				fogDepth(V3{ 0, 0, 0 }, V3{ 0, 0, 1 }), fogDepth(V3{ 0, 0, 0 }, sunDir), fogSource.x, fogSource.y, fogSource.z);
		}
		// texture maps: "GIMP", version 1, entries; per entry: material, kind (0: solid share, bytes; 1: colour, 3 floats), width, height, data
		{
			const std::string mp = std::string(argv[2]) + ".maps";
			FILE *q = std::getenv("GI_NO_MAPS") ? NULL : std::fopen(mp.c_str(), "rb");
			if (q) {
				_fseeki64(q, 0, SEEK_END); const long long n = _ftelli64(q); _fseeki64(q, 0, SEEK_SET);
				texMapData.resize((size_t)n);
				if (std::fread(texMapData.data(), 1, (size_t)n, q) != (size_t)n || n < 12 || std::memcmp(texMapData.data(), "GIMP", 4)) { std::printf("cannot read %s\n", mp.c_str()); return 1; }
				std::fclose(q);
				texMaps.assign(matIn.size(), TexMap{ 0, 0, NULL, NULL });
				size_t o = 12; int na = 0, nc = 0;
				const uint32_t cnt = *(const uint32_t *)(texMapData.data() + 8);
				for (uint32_t e = 0; e < cnt; e++) {
					if (o + 16 > texMapData.size()) { std::printf("%s is cut short\n", mp.c_str()); return 1; }
					const int32_t *hd = (const int32_t *)(texMapData.data() + o); o += 16;
					const size_t bytes = (size_t)hd[2] * hd[3] * (hd[1] ? 12 : 1);
					if (hd[0] < 0 || (size_t)hd[0] >= matIn.size() || o + bytes > texMapData.size()) { std::printf("%s is cut short\n", mp.c_str()); return 1; }
					TexMap &tm = texMaps[hd[0]];
					// one size per material: the colour map decides it when both exist, so they are stored at the same size
					tm.w = hd[2]; tm.h = hd[3];
					if (hd[1]) { tm.rgb = (const float *)(texMapData.data() + o); nc++; } else { tm.a = texMapData.data() + o; na++; }
					o += bytes;
				}
				std::printf("texture maps: %d materials by how solid they are, %d by colour\n", na, nc);
			}
		}
	}
	std::vector<uint8_t> tsky(H.numInstances, 0);
	if (argc > 5 && argv[5][0] && std::strcmp(argv[5], "-")) {
		FILE *g = std::fopen(argv[5], "rb");
		if (g) { std::fseek(g, 12, SEEK_SET); if (std::fread(tsky.data(), 1, tsky.size(), g) != tsky.size()) std::printf("short .tsky\n"); std::fclose(g); }
	}

	gVerts = verts.data();
	// <inputs>.cards (tools/billboard_cards.py): where the vertices of the camera-facing backdrop trees and bushes
	// are in the source scene. In the world file they all sit on their plant's axis (the renderer turns the cards
	// towards the camera), so their triangles have no area and would block nothing; the source render shades the
	// ground with them. Only the blocking triangles use these positions, the light samples stay where they are.
	std::vector<float> cardXYZ; std::vector<uint8_t> hasCard;
	{
		const std::string cp = std::string(argv[2]) + ".cards";
		FILE *q = std::getenv("GI_NO_CARDS") ? NULL : std::fopen(cp.c_str(), "rb");
		if (q) {
			char mg[4]; uint32_t hd[2] = { 0, 0 };
			if (std::fread(mg, 1, 4, q) != 4 || std::memcmp(mg, "TBBC", 4) || std::fread(hd, 4, 2, q) != 2) { std::printf("cannot read %s\n", cp.c_str()); return 1; }
			cardXYZ.assign((size_t)H.numVerts * 3, 0.0f); hasCard.assign(H.numVerts, 0);
			for (uint32_t k = 0; k < hd[1]; k++) {
				uint32_t vi; float p[3];
				if (std::fread(&vi, 4, 1, q) != 1 || std::fread(p, 4, 3, q) != 3) { std::printf("%s is cut short\n", cp.c_str()); return 1; }
				if (vi < H.numVerts) { cardXYZ[(size_t)vi * 3] = p[0]; cardXYZ[(size_t)vi * 3 + 1] = p[1]; cardXYZ[(size_t)vi * 3 + 2] = p[2]; hasCard[vi] = 1; }
			}
			std::fclose(q);
			std::printf("cards: %u vertices placed as in the source\n", hd[1]);
		}
	}
	auto blockPos = [&](uint32_t vi) { return hasCard.empty() || !hasCard[vi] ? V3{ verts[vi].xyz[0], verts[vi].xyz[1], verts[vi].xyz[2] } : V3{ cardXYZ[(size_t)vi * 3], cardXYZ[(size_t)vi * 3 + 1], cardXYZ[(size_t)vi * 3 + 2] }; };
	if (const char *e = std::getenv("GI_SMALL_CUTOUT")) smallCutout = (float)std::atof(e);
	if (std::getenv("GI_CUTOUT_OPAQUE")) cutoutOpaque = 1;
	// diagnostics (GI_ALL_CAST, with GI_RAYS): glass, water, glow and decals are in the scene too, so that rays
	// from a camera meet everything the game draws (tools/audit_missing.py)
	const bool allCast = std::getenv("GI_ALL_CAST") != NULL;
	whiteSky = std::getenv("GI_WHITE_SKY") != NULL;
	if (const char *e = std::getenv("GI_CARD_LIMIT")) cardLimit = std::min(std::max(std::atoi(e), 0), 64);
	// DevoGI transport: none of the Cycles-only behaviour, no calibration gain
	if (const char *e = std::getenv("DEVOGI_LOOK")) devoLook = std::strcmp(e, "neutral") ? 1 : 0;
	if (const char *e = std::getenv("DEVOGI_BOUNCES")) devoBounces = std::max(2, std::min(24, std::atoi(e)));
	if (!devoLook) { devoSat = 1.0f; devoAO = 0.0f; }
	cardLimit = 0; fogOn = false; bounceGain = 1.0f; bounceGain2 = 1.0f;
	std::fill(matKeep.begin(), matKeep.end(), 1.0f);
	{
		// DevoGI's colour bleeding (DG_Bake, surface colours): from grey by the saturation, brightest channel at most 0.9
		auto boost = [](float *c) {
			const float l = 0.2126f * c[0] + 0.7152f * c[1] + 0.0722f * c[2];
			float m = 0.0f;
			for (int k = 0; k < 3; k++) { c[k] = std::max(0.0f, l + (c[k] - l) * devoSat); m = std::max(m, c[k]); }
			if (m > 0.9f) for (int k = 0; k < 3; k++) c[k] *= 0.9f / m;
		};
		for (MatIn &m : matIn) { float c[3] = { m.alb.x, m.alb.y, m.alb.z }; boost(c); m.alb = { c[0], c[1], c[2] }; }
		for (TexMap &tm : texMaps) if (tm.rgb) { float *c = const_cast<float *>(tm.rgb); for (size_t k = 0; k < (size_t)tm.w * tm.h; k++) boost(c + k * 3); }
	}
	std::printf("DevoGI transport (%s): %d bounces, %d rays, saturation %.2f, ao %.2f over %.0f units, no fog, no card limit, gain 1\n",
		devoLook ? "DevoGI look" : "neutral", devoBounces, NR, devoSat, devoAO, devoAODist);
	std::printf("cutouts under radius %.0f block no light; a ray crosses at most %d cards\n", smallCutout, cardLimit);
	placements.assign(H.numMeshes, 0);
	for (const Instance &i : finst) if (i.mesh < H.numMeshes) placements[i.mesh]++;

	// one hierarchy per mesh: detail level 0, light-blocking materials. Small swaying things (grass, flowers, fallen
	// leaves) are left out: they block next to nothing and there are tens of thousands of them.
	meshRoot.assign(H.numMeshes, -1);
	std::vector<float> mlo(H.numMeshes * 3, 1e30f), mhi(H.numMeshes * 3, -1e30f);
	for (uint32_t mi = 0; mi < H.numMeshes; mi++) {
		const Mesh &m = meshes[mi];
		if (!placements[mi] || !m.numLods) continue;
		const size_t first = tris.size();
		for (uint32_t s = m.lodFirstSub[0]; s < m.lodFirstSub[0] + m.lodNumSubs[0]; s++) {
			const Submesh &sb = subs[s];
			if (!matIn[sb.material].casts && !allCast) continue;
			if (((mats[sb.material].flags >> 1) & 7) == 2 && m.radius < smallCutout) continue;
			for (uint32_t k = 0; k + 2 < sb.numIndexes; k += 3) {
				const uint32_t i0 = idx[m.firstIndex + sb.firstIndex + k], i1 = idx[m.firstIndex + sb.firstIndex + k + 1], i2 = idx[m.firstIndex + sb.firstIndex + k + 2];
				if (i0 >= m.numVerts || i1 >= m.numVerts || i2 >= m.numVerts) continue;
				const V3 pa = blockPos(m.firstVert + i0), pb = blockPos(m.firstVert + i1), pc = blockPos(m.firstVert + i2);
				const V3 tn = cross(pb - pa, pc - pa); const float tl = std::sqrt(dot(tn, tn));
				if (tl < 1e-9f) continue;
				tris.push_back({ pa, pb - pa, pc - pa, tn * (1.0f / tl), sb.material, { m.firstVert + i0, m.firstVert + i1, m.firstVert + i2 } });
			}
		}
		if (tris.size() == first) continue;
		const size_t ofirst = order.size();
		for (size_t i = first; i < tris.size(); i++) order.push_back((int)i);
		meshRoot[mi] = build((int)ofirst, (int)(tris.size() - first));
		const Node &r = nodes[meshRoot[mi]];
		for (int k = 0; k < 3; k++) { mlo[mi * 3 + k] = r.lo[k]; mhi[mi * 3 + k] = r.hi[k]; }
	}
	// placements
	insts.resize(H.numInstances); instValid.assign(H.numInstances, 0);
	for (uint32_t i = 0; i < H.numInstances; i++) {
		const Instance &fi = finst[i]; Inst &in = insts[i];
		in.mesh = (int)fi.mesh;
		for (int r = 0; r < 3; r++) { for (int c = 0; c < 3; c++) in.R[r * 3 + c] = fi.m[r * 4 + c]; in.t[r] = fi.m[r * 4 + 3]; }
		const float *R = in.R;
		const float det = R[0] * (R[4] * R[8] - R[5] * R[7]) - R[1] * (R[3] * R[8] - R[5] * R[6]) + R[2] * (R[3] * R[7] - R[4] * R[6]);
		const float id = std::fabs(det) > 1e-20f ? 1.0f / det : 0.0f;
		in.Ri[0] = (R[4] * R[8] - R[5] * R[7]) * id; in.Ri[1] = (R[2] * R[7] - R[1] * R[8]) * id; in.Ri[2] = (R[1] * R[5] - R[2] * R[4]) * id;
		in.Ri[3] = (R[5] * R[6] - R[3] * R[8]) * id; in.Ri[4] = (R[0] * R[8] - R[2] * R[6]) * id; in.Ri[5] = (R[2] * R[3] - R[0] * R[5]) * id;
		in.Ri[6] = (R[3] * R[7] - R[4] * R[6]) * id; in.Ri[7] = (R[1] * R[6] - R[0] * R[7]) * id; in.Ri[8] = (R[0] * R[4] - R[1] * R[3]) * id;
		instValid[i] = tsky[i] < 204 && id != 0.0f;
		for (size_t bx = 0; bx + 5 < interiorBoxes.size(); bx += 6) {
			const float *q = &interiorBoxes[bx];
			if (fi.center[0] > q[0] && fi.center[1] > q[1] && fi.center[2] > q[2] && fi.center[0] < q[3] && fi.center[1] < q[4] && fi.center[2] < q[5])
				instValid[i] = 0;
		}
		if (meshRoot[in.mesh] < 0 || id == 0.0f) continue;
		for (int k = 0; k < 3; k++) { in.lo[k] = 1e30f; in.hi[k] = -1e30f; }
		for (int c = 0; c < 8; c++) {
			const V3 p = mulR(R, V3{ (c & 1) ? mhi[in.mesh * 3] : mlo[in.mesh * 3], (c & 2) ? mhi[in.mesh * 3 + 1] : mlo[in.mesh * 3 + 1], (c & 4) ? mhi[in.mesh * 3 + 2] : mlo[in.mesh * 3 + 2] });
			const float w[3] = { p.x + in.t[0], p.y + in.t[1], p.z + in.t[2] };
			for (int k = 0; k < 3; k++) { in.lo[k] = std::min(in.lo[k], w[k]); in.hi[k] = std::max(in.hi[k], w[k]); }
		}
		torder.push_back((int)i);
	}
	const int casters = (int)torder.size();
	tnodes.reserve(torder.size() * 2);
	tbuild(0, (int)torder.size());
	std::printf("scene: %zu triangles in %d placements, %.0f s\n", tris.size(), casters, secs()); std::fflush(stdout);

	for (int i = 0; i < NR; i++) {
		const float u = (i + 0.5f) / NR, v = std::fmod(i * 0.61803399f, 1.0f);
		const float r = std::sqrt(u), ph = 6.2831853f * v;
		dirs.push_back({ r * std::cos(ph), r * std::sin(ph), std::sqrt(1.0f - u) });
	}
	// diagnostics: GI_RAYS="in.bin out.bin": single rays (count, then origin and direction per ray, floats; out: the
	// distance to what the ray meets, -1 = nothing)
	if (const char *e = std::getenv("GI_RAYS")) {
		char pin[512], pout[512];
		if (std::sscanf(e, "%511s %511s", pin, pout) != 2) return 1;
		FILE *q = std::fopen(pin, "rb"); if (!q) return 1;
		uint32_t n = 0; if (std::fread(&n, 4, 1, q) != 1) return 1;
		std::vector<float> pts((size_t)n * 6); if (std::fread(pts.data(), 4, pts.size(), q) != pts.size()) return 1;
		std::fclose(q);
		if (const char *e2 = std::getenv("GI_CUTOUT_OPAQUE")) cutoutOpaque = std::max(1, std::atoi(e2));
		// GI_RAYS_INFO: three numbers per ray instead of one: distance, mesh and material of what it meets
		const bool info = std::getenv("GI_RAYS_INFO") != NULL;
		std::vector<float> res((size_t)n * (info ? 3 : 1), -1.0f);
		std::atomic<uint32_t> nextR{ 0 };
		std::vector<std::thread> th;
		for (unsigned t = 0; t < std::max(1u, std::thread::hardware_concurrency()); t++) th.emplace_back([&]() {
			for (;;) {
				const uint32_t i = nextR.fetch_add(1); if (i >= n) break;
				const float *pp = &pts[(size_t)i * 6];
				Hit h;
				if (sceneTrace(V3{ pp[0], pp[1], pp[2] }, norm(V3{ pp[3], pp[4], pp[5] }), FAR_T, h, i * 2654435761u + 5u, false)) {
					if (info) { res[(size_t)i * 3] = h.t; res[(size_t)i * 3 + 1] = (float)insts[h.inst].mesh; res[(size_t)i * 3 + 2] = (float)tris[h.tri].mat; }
					else res[i] = h.t;
				}
			}
		});
		for (auto &t : th) t.join();
		q = std::fopen(pout, "wb"); if (!q) return 1;
		std::fwrite(res.data(), 4, res.size(), q); std::fclose(q);
		std::printf("rays: %u\n", n);
		return 0;
	}
	// diagnostics: GI_PROBE="in.bin out.bin": the sky light at given points, traced exactly there (lifted GI_LIFT units
	// along the normal), 256 rays each. in: count, then position and normal per point (floats); out: 3 floats per point
	if (const char *e = std::getenv("GI_PROBE")) {
		char pin[512], pout[512];
		if (std::sscanf(e, "%511s %511s", pin, pout) != 2) return 1;
		FILE *q = std::fopen(pin, "rb"); if (!q) return 1;
		uint32_t n = 0; if (std::fread(&n, 4, 1, q) != 1) return 1;
		std::vector<float> pts((size_t)n * 6); if (std::fread(pts.data(), 4, pts.size(), q) != pts.size()) return 1;
		std::fclose(q);
		if (const char *e2 = std::getenv("GI_LIFT")) sampleLift = (float)std::atof(e2);
		std::vector<float> res((size_t)n * 15, 0.0f);
		std::atomic<uint32_t> nextP{ 0 };
		std::vector<std::thread> th;
		const int nt = std::max(1u, std::thread::hardware_concurrency());
		for (int t = 0; t < nt; t++) th.emplace_back([&]() {
			for (;;) {
				const uint32_t i = nextP.fetch_add(1); if (i >= n) break;
				const float *pp = &pts[(size_t)i * 6];
				const V3 nn = norm(V3{ pp[3], pp[4], pp[5] });
				V3 acc = { 0, 0, 0 }, split[4] = { { 0, 0, 0 }, { 0, 0, 0 }, { 0, 0, 0 }, { 0, 0, 0 } };
				probeSplit = split;
				for (int r = 0; r < 4; r++) gather(V3{ pp[0], pp[1], pp[2] } + nn * sampleLift, nn, i * 2654435761u + (uint32_t)r * 977u + 13u, 0, NR, 1, acc);
				float *o = &res[(size_t)i * 15];
				o[0] = acc.x / (4.0f * NR); o[1] = acc.y / (4.0f * NR); o[2] = acc.z / (4.0f * NR);
				for (int k = 0; k < 4; k++) { o[3 + k * 3] = split[k].x / (4.0f * NR); o[4 + k * 3] = split[k].y / (4.0f * NR); o[5 + k * 3] = split[k].z / (4.0f * NR); }
			}
		});
		for (auto &t : th) t.join();
		q = std::fopen(pout, "wb"); if (!q) return 1;
		std::fwrite(res.data(), 4, res.size(), q); std::fclose(q);
		std::printf("probe: %u points\n", n);
		return 0;
	}
	const V3 zero = { 0, 0, 0 };
	vS.assign(H.numVerts, zero); vB.assign(H.numVerts, zero); vB2.assign(H.numVerts, zero); vertBaked.assign(H.numVerts, 0);
	iS.assign(H.numInstances, zero); iB.assign(H.numInstances, zero); iB2.assign(H.numInstances, zero);
	aoV.assign(H.numVerts, 1.0f); aoI.assign(H.numInstances, 1.0f);
	instBase.assign(H.numInstances, -1);
	long long xTotal = 0, xInst = 0;
	if (perPlacement) {
		std::vector<uint8_t> meshStatic(H.numMeshes, 0);
		for (uint32_t mi = 0; mi < H.numMeshes; mi++) {
			const Mesh &m = meshes[mi];
			// only meshes that are mostly static and opaque: a tree's few trunk vertices are not worth a sample for
			// each of its leaf vertices (samples are stored for the whole mesh, in its vertex order)
			std::vector<uint8_t> used(m.numVerts, 0); uint32_t nu = 0;
			for (uint32_t l = 0; l < m.numLods && l < 3; l++)
				for (uint32_t s = m.lodFirstSub[l]; s < m.lodFirstSub[l] + m.lodNumSubs[l]; s++) {
					const Submesh &sb = subs[s];
					if (!staticOpaque(mats[sb.material].flags)) continue;
					for (uint32_t k = 0; k < sb.numIndexes; k++) {
						const uint32_t vi = idx[m.firstIndex + sb.firstIndex + k];
						if (vi < m.numVerts && !used[vi]) { used[vi] = 1; nu++; }
					}
				}
			// ... or that have a good many such vertices: a building with its vines merged in (16 meshes, 480 placements)
			// is under the 60 % and had one value for the whole of it, 30 % too dark on its shaded walls
			meshStatic[mi] = nu > 0 && (nu * 10u >= m.numVerts * 6u || (nu >= 2000u && nu * 4u >= m.numVerts));
		}
		for (uint32_t i = 0; i < H.numInstances; i++) {
			const int mi = insts[i].mesh;
			if (placements[mi] > 1 && meshStatic[mi] && instValid[i]) { instBase[i] = xTotal; xTotal += meshes[mi].numVerts; xInst++; }
		}
		xS.assign((size_t)xTotal, zero); xB.assign((size_t)xTotal, zero); xB2.assign((size_t)xTotal, zero); xBaked.assign((size_t)xTotal, 0);
		aoX.assign((size_t)xTotal, 1.0f);
		std::printf("repeated meshes: %lld placements, %lld vertex samples\n", xInst, xTotal); std::fflush(stdout);
	}
	const int threads = std::max(1u, std::thread::hardware_concurrency());
	if (const char *e = std::getenv("GI_REGION")) std::sscanf(e, "%f %f %f %f", &regionC[0], &regionC[1], &regionC[2], &regionR);
	if (const char *e = std::getenv("GI_PASSES")) maxPass = std::atoi(e);
	if (const char *e = std::getenv("GI_PULL")) samplePull = (float)std::atof(e);
	if (const char *e = std::getenv("GI_LIFT")) sampleLift = (float)std::atof(e);
	if (const char *e = std::getenv("GI_SMOOTH")) smoothShare = (float)std::atof(e);
	// The three parts (sky, first bounce, second bounce) of every sample can be kept (GI_RAW_OUT=file) and read back
	// instead of traced (GI_RAW_IN=file): the factors on the bounces are then a matter of seconds, not hours.
	auto rawIO = [&](const char *path, bool write) -> bool {
		FILE *r = std::fopen(path, write ? "wb" : "rb");
		if (!r) return false;
		uint32_t hd[4] = { 0x31524754u, H.numVerts, H.numInstances, (uint32_t)xTotal }, in[4];
		bool ok = true;
		if (write) std::fwrite(hd, 4, 4, r);
		else ok = std::fread(in, 4, 4, r) == 4 && in[0] == hd[0] && in[1] == hd[1] && in[2] == hd[2] && in[3] == hd[3];
		auto io = [&](void *ptr, size_t bytes) { if (ok && bytes) ok = (write ? std::fwrite(ptr, 1, bytes, r) : std::fread(ptr, 1, bytes, r)) == bytes; };
		io(vS.data(), vS.size() * sizeof(V3)); io(vB.data(), vB.size() * sizeof(V3)); io(vB2.data(), vB2.size() * sizeof(V3)); io(vertBaked.data(), vertBaked.size());
		io(iS.data(), iS.size() * sizeof(V3)); io(iB.data(), iB.size() * sizeof(V3)); io(iB2.data(), iB2.size() * sizeof(V3));
		io(xS.data(), xS.size() * sizeof(V3)); io(xB.data(), xB.size() * sizeof(V3)); io(xB2.data(), xB2.size() * sizeof(V3)); io(xBaked.data(), xBaked.size());
		std::fclose(r);
		return ok;
	};
	const char *rawIn = std::getenv("GI_RAW_IN"), *rawOut = std::getenv("GI_RAW_OUT");
	if (rawIn) {
		if (!rawIO(rawIn, false)) { std::printf("cannot read %s (or it belongs to another world file)\n", rawIn); return 1; }
		std::printf("parts read from %s\n", rawIn);
	} else {
		// DevoGI chain: sky (pass 1), first bounce off the sky- and sunlit scene (pass 2), then devoBounces - 1 more
		// bounces, each off the previous one (pass 3 reads B, writes B2). Every gather is scaled by the AO factor, as
		// DevoGI's gi_compose does each bounce. B ends up holding the sum of all bounces.
		auto aoScale = [&](std::vector<V3> &v, std::vector<V3> &i, std::vector<V3> &x) {
			if (devoAO <= 0.0f) return;
			for (size_t k = 0; k < v.size(); k++) v[k] = v[k] * devoAOFactor(aoV[k]);
			for (size_t k = 0; k < i.size(); k++) i[k] = i[k] * devoAOFactor(aoI[k]);
			for (size_t k = 0; k < x.size(); k++) x[k] = x[k] * devoAOFactor(aoX[k]);
		};
		runPass(1, threads); aoScale(vS, iS, xS);
		std::printf("sky: %lld rays so far, %.0f s\n", (long long)rayCount, secs()); std::fflush(stdout);
		runPass(2, threads); aoScale(vB, iB, xB);
		std::printf("bounce 1/%d: %lld rays so far, %.0f s\n", devoBounces, (long long)rayCount, secs()); std::fflush(stdout);
		std::vector<V3> sv = vB, si = iB, sx = xB;		// running sum of all bounces
		for (int b = 2; b <= devoBounces && maxPass >= 3; b++) {
			devoRayShare = b <= 3 ? 2 : 1;
			runPass(3, threads); aoScale(vB2, iB2, xB2);
			for (size_t k = 0; k < sv.size(); k++) sv[k] = sv[k] + vB2[k];
			for (size_t k = 0; k < si.size(); k++) si[k] = si[k] + iB2[k];
			for (size_t k = 0; k < sx.size(); k++) sx[k] = sx[k] + xB2[k];
			vB.swap(vB2); iB.swap(iB2); xB.swap(xB2);	// this bounce is what the next one sees
			std::printf("bounce %d/%d: %lld rays so far, %.0f s\n", b, devoBounces, (long long)rayCount, secs()); std::fflush(stdout);
		}
		vB.swap(sv); iB.swap(si); xB.swap(sx);
		std::fill(vB2.begin(), vB2.end(), zero); std::fill(iB2.begin(), iB2.end(), zero); std::fill(xB2.begin(), xB2.end(), zero);
		if (rawOut) std::printf("parts %s %s\n", rawIO(rawOut, true) ? "written to" : "NOT written to", rawOut);
	}
	if (bounceGain2 < 0.0f) bounceGain2 = bounceGain;

	// vertices that share a position and normal (UV seams) get the same value; then one smoothing step along edges
	std::vector<V3> light(H.numVerts, zero);
	for (uint32_t i = 0; i < H.numVerts; i++) light[i] = vS[i] + vB[i] * bounceGain + vB2[i] * bounceGain2;
	auto finish = [&](const Mesh &m, V3 *lightM, const uint8_t *bakedM) {
		V3 *light = lightM - m.firstVert; const uint8_t *vertBaked = bakedM - m.firstVert;		// indexed like the world's arrays below
		std::unordered_map<uint64_t, std::pair<V3, int>> weld;
		auto key = [&](uint32_t vi) {
			const Vertex &v = verts[vi];
			uint64_t k = 1469598103934665603ULL;
			const int q[6] = { (int)std::lround(v.xyz[0] * 8), (int)std::lround(v.xyz[1] * 8), (int)std::lround(v.xyz[2] * 8), (int)std::lround(v.normal[0] * 8), (int)std::lround(v.normal[1] * 8), (int)std::lround(v.normal[2] * 8) };
			for (int j = 0; j < 6; j++) { k ^= (uint32_t)q[j]; k *= 1099511628211ULL; }
			return k; };
		for (uint32_t vi = m.firstVert; vi < m.firstVert + m.numVerts; vi++)
			if (vertBaked[vi]) { auto &e = weld[key(vi)]; e.first = e.second ? e.first + light[vi] : light[vi]; e.second++; }
		for (uint32_t vi = m.firstVert; vi < m.firstVert + m.numVerts; vi++)
			if (vertBaked[vi]) { const auto &e = weld[key(vi)]; light[vi] = e.first * (1.0f / e.second); }
		std::vector<V3> sum(m.numVerts, zero); std::vector<float> wsum(m.numVerts, 0.0f);
		for (uint32_t l = 0; l < m.numLods && l < 3; l++)
			for (uint32_t s = m.lodFirstSub[l]; s < m.lodFirstSub[l] + m.lodNumSubs[l]; s++) {
				const Submesh &sb = subs[s];
				if (!staticOpaque(mats[sb.material].flags)) continue;
				for (uint32_t k = 0; k + 2 < sb.numIndexes; k += 3) {
					uint32_t i3[3];
					for (int j = 0; j < 3; j++) i3[j] = idx[m.firstIndex + sb.firstIndex + k + j];
					if (i3[0] >= m.numVerts || i3[1] >= m.numVerts || i3[2] >= m.numVerts) continue;
					for (int j = 0; j < 3; j++) {
						const uint32_t a = i3[j], b = i3[(j + 1) % 3];
						const Vertex &va = verts[m.firstVert + a], &vb = verts[m.firstVert + b];
						const float nd = va.normal[0] * vb.normal[0] + va.normal[1] * vb.normal[1] + va.normal[2] * vb.normal[2];
						if (nd < 0.9f || !vertBaked[m.firstVert + a] || !vertBaked[m.firstVert + b]) continue;
						sum[a] = sum[a] + light[m.firstVert + b]; wsum[a] += 1.0f;
						sum[b] = sum[b] + light[m.firstVert + a]; wsum[b] += 1.0f;
					}
				}
			}
		for (uint32_t j = 0; j < m.numVerts; j++)
			if (wsum[j] > 0.0f) light[m.firstVert + j] = light[m.firstVert + j] * (1.0f - smoothShare) + sum[j] * (smoothShare / wsum[j]);
	};
	for (uint32_t mi = 0; mi < H.numMeshes; mi++)
		if (placements[mi] == 1) finish(meshes[mi], light.data() + meshes[mi].firstVert, vertBaked.data() + meshes[mi].firstVert);
	// the normal map's share, by the material of the first triangle that uses a vertex (see matKeep)
	std::vector<float> vertKeep(H.numVerts, 1.0f), meshKeep(H.numMeshes, 1.0f);
	{
		std::vector<uint8_t> set(H.numVerts, 0);
		for (uint32_t mi = 0; mi < H.numMeshes; mi++) {
			const Mesh &m = meshes[mi];
			for (uint32_t l = 0; l < m.numLods && l < 3; l++)
				for (uint32_t s = m.lodFirstSub[l]; s < m.lodFirstSub[l] + m.lodNumSubs[l]; s++) {
					const Submesh &sb = subs[s]; const float kp = matKeep[sb.material];
					for (uint32_t k = 0; k < sb.numIndexes; k++) {
						const uint32_t vi = idx[m.firstIndex + sb.firstIndex + k];
						if (vi < m.numVerts && !set[m.firstVert + vi]) { set[m.firstVert + vi] = 1; vertKeep[m.firstVert + vi] = kp; }
					}
				}
			double sum = 0.0;
			for (uint32_t j = 0; j < m.numVerts; j++) sum += vertKeep[m.firstVert + j];
			if (m.numVerts) meshKeep[mi] = (float)(sum / m.numVerts);
		}
		for (uint32_t i = 0; i < H.numVerts; i++) light[i] = light[i] * vertKeep[i];
	}
	// repeated meshes: each placement's own values, the same welding and smoothing; vertices no opaque triangle uses
	// get the placement's value for their direction. Written next to the .tgi as <name>.tgix: "TGX1", version 1,
	// placements, samples, row width, then the first sample of every placement (int32, -1 = none) and 4 bytes per sample.
	if (xTotal > 0) {
		for (size_t i = 0; i < (size_t)xTotal; i++) xS[i] = xS[i] + xB[i] * bounceGain + xB2[i] * bounceGain2;
		std::vector<V3>().swap(xB); std::vector<V3>().swap(xB2);
		for (uint32_t i = 0; i < H.numInstances; i++) {
			if (instBase[i] < 0) continue;
			const Inst &in = insts[i]; const Mesh &m = meshes[in.mesh];
			V3 *L = xS.data() + instBase[i]; const uint8_t *Bk = xBaked.data() + instBase[i];
			finish(m, L, Bk);
			const V3 il = iS[i] + iB[i] * bounceGain + iB2[i] * bounceGain2;
			for (uint32_t j = 0; j < m.numVerts; j++) {
				if (Bk[j]) continue;
				const Vertex &v = verts[m.firstVert + j];
				V3 n = { v.normal[0], v.normal[1], v.normal[2] };
				L[j] = dot(n, n) < 1e-8f ? il : il * facing(norm(mulRT(in.Ri, n)));
			}
			for (uint32_t j = 0; j < m.numVerts; j++) L[j] = L[j] * vertKeep[m.firstVert + j];
		}
		const uint32_t W = 8192;
		std::string xn = std::string(argv[3]) + "x";
		FILE *x = std::fopen(xn.c_str(), "wb");
		if (!x) { std::printf("cannot write %s\n", xn.c_str()); return 1; }
		auto enc8 = [](float v) { return (uint8_t)std::min(255.0f, 255.0f * std::sqrt(std::max(v, 0.0f) * 0.5f) + 0.5f); };
		const uint32_t xh[4] = { 1, H.numInstances, (uint32_t)xTotal, W };
		std::fwrite("TGX1", 1, 4, x); std::fwrite(xh, 4, 4, x);
		std::vector<int32_t> base(H.numInstances);
		for (uint32_t i = 0; i < H.numInstances; i++) base[i] = (int32_t)instBase[i];
		std::fwrite(base.data(), 4, base.size(), x);
		std::vector<uint8_t> xo((size_t)xTotal * 4);
		for (size_t i = 0; i < (size_t)xTotal; i++) { xo[i * 4] = enc8(xS[i].x); xo[i * 4 + 1] = enc8(xS[i].y); xo[i * 4 + 2] = enc8(xS[i].z); xo[i * 4 + 3] = 255; }
		std::fwrite(xo.data(), 1, xo.size(), x); std::fclose(x);
		std::printf("wrote %s: %lld samples\n", xn.c_str(), xTotal);
	}

	auto enc = [](float v) { return (uint8_t)std::min(255.0f, 255.0f * std::sqrt(std::max(v, 0.0f) * 0.5f) + 0.5f); };
	FILE *o = std::fopen(argv[3], "wb");
	if (!o) { std::printf("cannot write %s\n", argv[3]); return 1; }
	const uint32_t head[3] = { 1, H.numVerts, H.numInstances };
	std::fwrite("TGI1", 1, 4, o); std::fwrite(head, 4, 3, o);
	std::fwrite(&sunE, sizeof(float), 3, o);			// the sun's light on a surface facing it, same units
	std::vector<uint8_t> out((size_t)H.numVerts * 4);
	long long nb = 0; double sv[3] = { 0, 0, 0 }, bv[3] = { 0, 0, 0 };
	for (uint32_t i = 0; i < H.numVerts; i++) {
		out[i * 4] = enc(light[i].x); out[i * 4 + 1] = enc(light[i].y); out[i * 4 + 2] = enc(light[i].z); out[i * 4 + 3] = vertBaked[i] ? 255 : 0;
		if (vertBaked[i]) { nb++; sv[0] += vS[i].x; sv[1] += vS[i].y; sv[2] += vS[i].z; bv[0] += vB[i].x + vB2[i].x; bv[1] += vB[i].y + vB2[i].y; bv[2] += vB[i].z + vB2[i].z; }
	}
	std::fwrite(out.data(), 1, out.size(), o);
	out.assign((size_t)H.numInstances * 4, 0);
	long long ni = 0;
	for (uint32_t i = 0; i < H.numInstances; i++) {
		const V3 l = (iS[i] + iB[i] * bounceGain + iB2[i] * bounceGain2) * meshKeep[insts[i].mesh];
		out[i * 4] = enc(l.x); out[i * 4 + 1] = enc(l.y); out[i * 4 + 2] = enc(l.z); out[i * 4 + 3] = instValid[i] ? 255 : 0;
		ni += instValid[i];
	}
	std::fwrite(out.data(), 1, out.size(), o); std::fclose(o);
	if (argc > 6 && std::strcmp(argv[6], "-")) {
		FILE *d = std::fopen(argv[6], "wb");
		if (d) {
			std::fwrite(vS.data(), sizeof(V3), vS.size(), d); std::fwrite(vB.data(), sizeof(V3), vB.size(), d); std::fwrite(vB2.data(), sizeof(V3), vB2.size(), d);
			std::fwrite(vertBaked.data(), 1, vertBaked.size(), d);
			std::fwrite(iS.data(), sizeof(V3), iS.size(), d); std::fwrite(iB.data(), sizeof(V3), iB.size(), d); std::fwrite(iB2.data(), sizeof(V3), iB2.size(), d);
			std::fclose(d);
		}
	}
	const double n = (double)std::max(nb, 1LL);
	std::printf("{\"seconds\": %.0f, \"threads\": %d, \"rays_per_vertex\": %d, \"rays\": %lld, \"scene_triangles\": %zu, \"vertices\": %u, \"vertices_baked\": %lld, \"placements_baked\": %lld,\n"
		" \"mean_sky_rgb\": [%.4f, %.4f, %.4f], \"mean_bounce_rgb\": [%.4f, %.4f, %.4f]}\n",
		secs(), threads, NR, (long long)rayCount, tris.size(), H.numVerts, nb, ni, sv[0] / n, sv[1] / n, sv[2] / n, bv[0] / n, bv[1] / n, bv[2] / n);
	return 0;
}
