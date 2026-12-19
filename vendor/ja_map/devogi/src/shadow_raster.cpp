// Rasterises the casters of a cooked world into a sun depth map: the exact part of tools/bake_sun_shadow.py.
//   shadow_raster <world.tworld> <job file> <out.raw> [layers]
// job (written by bake_sun_shadow.py): "SJOB", width, height, sub-cells per texel side, rank, materials;
//   12 doubles world -> (texel u, texel v, depth 0..1); double smallest casting placement radius;
//   per material: int casts, int alpha map width, height (0, 0 = opaque), then width * height bytes (1 = solid).
// out: width * height unsigned 16-bit depths, 65535 = nothing.
//
// Every triangle is rasterised at the centres of the sub-cells (sub * sub per texel), keeping the nearest depth;
// cutout materials are tested against their alpha map at each centre. A texel then takes the rank-th smallest of
// its sub-cells' depths. With 3 x 3 sub-cells and rank 4 a caster owns a texel when it covers about half of it:
// the edges of shadows are where they are in the source, not one texel outside (which is what marking every texel
// a caster touches gives, and what closes the gaps between balusters), and casters thinner than half a texel
// leave no blot.
//
// layers: two values per texel, depth and cover. Where a texel's sub-cells fall into two groups in depth (one gap
// between neighbours in the sorted list above 3 units and at least four times any other), the nearer group is a
// caster's edge over something farther: the texel keeps that group's deepest depth and the share of the texel it
// covers (65535 = all of it). Whatever lies behind is then shadowed by that share, and the renderer's blend of four
// texels puts the shadow's edge where the caster's edge is, to a fraction of a texel. A sloping surface alone has no
// such single gap and stays one group (cover 65535, the middle depth).
// The second value of an edge texel is packed: low 4 bits the share in fifteenths, high 12 bits how far behind the
// edge the surface in the rest of the texel lies, in depth steps (4095 = nothing there). The share of light that
// passes the edge reaches that surface only: anything still deeper has that surface in the way too. (Without the
// second depth a leaf card's edge over another card, or a step's edge over the next step, let its share of sun
// through to the ground behind both: thin lines of light inside shadows.)
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <cstring>
#include <cmath>
#include <vector>
#include <thread>
#include <atomic>
#include <algorithm>
#include <intrin.h>

#pragma pack(push, 1)
struct Mesh { uint32_t fv, nv, fi, ni, nl, lfs[3], lns[3]; float c[3], r; };
struct Sub { uint32_t mat, fi, ni, res; };
struct Inst { uint32_t mesh; float m[12], c[3], r; };
struct Vert { float xyz[3], n[3], st[2]; };
#pragma pack(pop)

struct Mat { int casts, aw, ah; const uint8_t *alpha; };

static std::vector<uint8_t> readAll(const char *p) {
	std::vector<uint8_t> b;
	FILE *f = std::fopen(p, "rb");
	if (!f) return b;
	_fseeki64(f, 0, SEEK_END); const long long n = _ftelli64(f); _fseeki64(f, 0, SEEK_SET);
	b.resize((size_t)n);
	size_t got = 0;
	while (got < (size_t)n) { const size_t k = std::fread(b.data() + got, 1, std::min<size_t>((size_t)n - got, 1u << 28), f); if (!k) break; got += k; }
	std::fclose(f);
	if (got != (size_t)n) b.clear();
	return b;
}

static int Ws, Hs;
static short *grid;		// unsigned 16-bit values, written with interlocked compare and exchange
static std::atomic<long long> nTris(0), nCells(0);

static inline void putMin(size_t i, uint16_t q) {
	uint16_t cur = (uint16_t)grid[i];
	while (q < cur) {
		const uint16_t was = (uint16_t)_InterlockedCompareExchange16(&grid[i], (short)q, (short)cur);
		if (was == cur) break;
		cur = was;
	}
}

// p: three corners (x, y in sub-cells, depth), uv: three texture corners or NULL
static void raster(const double p[3][3], const float (*uv)[2], const Mat *am, long long &cells) {
	double x0 = p[0][0], y0 = p[0][1], x1 = p[1][0], y1 = p[1][1], x2 = p[2][0], y2 = p[2][1];
	const double area = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0);
	if (area == 0.0 || !(area == area)) return;
	const double miny = std::min(y0, std::min(y1, y2)), maxy = std::max(y0, std::max(y1, y2));
	const double minx = std::min(x0, std::min(x1, x2)), maxx = std::max(x0, std::max(x1, x2));
	if (maxx < 0.0 || maxy < 0.0 || minx > (double)Ws || miny > (double)Hs) return;
	const int ya = std::max(0, (int)std::ceil(miny - 0.5)), yb = std::min(Hs - 1, (int)std::floor(maxy - 0.5));
	if (ya > yb) return;
	const double inv = 1.0 / area;
	// edge k runs from corner k to corner k + 1; a point is inside when all three edge values have the sign of the area
	const double ex[3] = { x1 - x0, x2 - x1, x0 - x2 }, ey[3] = { y1 - y0, y2 - y1, y0 - y2 };
	const double ox[3] = { x0, x1, x2 }, oy[3] = { y0, y1, y2 };
	const double sg = area > 0.0 ? 1.0 : -1.0;
	for (int y = ya; y <= yb; y++) {
		const double py = (double)y + 0.5;
		double lo = minx, hi = maxx;
		bool none = false;
		for (int k = 0; k < 3; k++) {
			// value( x ) = ex * ( py - oy ) - ey * ( x - ox ), times sg must be >= 0
			const double a = -ey[k] * sg, b = (ex[k] * (py - oy[k]) + ey[k] * ox[k]) * sg;
			if (a > 0.0) lo = std::max(lo, -b / a);
			else if (a < 0.0) hi = std::min(hi, -b / a);
			else if (b < 0.0) { none = true; break; }
		}
		if (none || lo > hi) continue;
		const int xa = std::max(0, (int)std::ceil(lo - 0.5)), xb = std::min(Ws - 1, (int)std::floor(hi - 0.5));
		for (int x = xa; x <= xb; x++) {
			const double px = (double)x + 0.5;
			// weights of the three corners
			const double w0 = ((x1 - px) * (y2 - py) - (y1 - py) * (x2 - px)) * inv;
			const double w1 = ((x2 - px) * (y0 - py) - (y2 - py) * (x0 - px)) * inv;
			const double w2 = 1.0 - w0 - w1;
			const double z = w0 * p[0][2] + w1 * p[1][2] + w2 * p[2][2];
			if (z > 1.0) continue;
			if (am) {
				const double u = w0 * uv[0][0] + w1 * uv[1][0] + w2 * uv[2][0], v = w0 * uv[0][1] + w1 * uv[1][1] + w2 * uv[2][1];
				int tx = (int)std::floor((u - std::floor(u)) * am->aw) % am->aw, ty = (int)std::floor((v - std::floor(v)) * am->ah) % am->ah;
				if (tx < 0) tx += am->aw;
				if (ty < 0) ty += am->ah;
				if (!am->alpha[(size_t)ty * am->aw + tx]) continue;
			}
			const double q = std::floor(z * 65535.0 + 0.5);
			putMin((size_t)y * Ws + x, (uint16_t)(q < 0.0 ? 0.0 : (q > 65534.0 ? 65534.0 : q)));
			cells++;
		}
	}
}

int main(int argc, char **argv) {
	if (argc < 4) { std::printf("usage: shadow_raster <world.tworld> <job> <out.raw> [layers] [cards=<file>]\n"); return 1; }
	// cards=<file> (tools/billboard_cards.py): where the vertices of the camera-facing backdrop trees and bushes are
	// in the source scene. In the world file they all sit on their plant's axis, so those plants would cast nothing.
	std::vector<float> cardXYZ; std::vector<uint8_t> hasCard; bool layersArg = false;
	const char *cardsPath = NULL;
	for (int a = 4; a < argc; a++) { if (!std::strcmp(argv[a], "layers")) layersArg = true; else if (!std::strncmp(argv[a], "cards=", 6)) cardsPath = argv[a] + 6; }
	const std::vector<uint8_t> w = readAll(argv[1]), job = readAll(argv[2]);
	if (w.size() < 112 || std::memcmp(w.data(), "TWLD", 4) || job.size() < 24 + 104 || std::memcmp(job.data(), "SJOB", 4)) { std::printf("cannot read the world or the job\n"); return 1; }
	const uint32_t *wh = (const uint32_t *)w.data();
	const uint32_t nmat = wh[2], nmesh = wh[3], nsub = wh[4], ninst = wh[5], nvert = wh[6];
	size_t o = 112 + (size_t)nmat * 80;
	const Mesh *meshes = (const Mesh *)(w.data() + o); o += (size_t)nmesh * sizeof(Mesh);
	const Sub *subs = (const Sub *)(w.data() + o); o += (size_t)nsub * sizeof(Sub);
	const Inst *insts = (const Inst *)(w.data() + o); o += (size_t)ninst * sizeof(Inst);
	const Vert *verts = (const Vert *)(w.data() + o); o += (size_t)nvert * sizeof(Vert);
	if (cardsPath) {
		const std::vector<uint8_t> cb = readAll(cardsPath);
		if (cb.size() < 12 || std::memcmp(cb.data(), "TBBC", 4)) { std::printf("cannot read %s\n", cardsPath); return 1; }
		const uint32_t cn = *(const uint32_t *)(cb.data() + 8);
		if (cb.size() < 12 + (size_t)cn * 16) { std::printf("%s is cut short\n", cardsPath); return 1; }
		cardXYZ.assign((size_t)nvert * 3, 0.0f); hasCard.assign(nvert, 0);
		for (uint32_t k = 0; k < cn; k++) {
			const uint8_t *q = cb.data() + 12 + (size_t)k * 16; const uint32_t vi = *(const uint32_t *)q;
			if (vi < nvert) { std::memcpy(&cardXYZ[(size_t)vi * 3], q + 4, 12); hasCard[vi] = 1; }
		}
		std::printf("cards: %u vertices placed as in the source\n", cn); std::fflush(stdout);
	}
	const uint32_t *indexes = (const uint32_t *)(w.data() + o);
	const int32_t *jh = (const int32_t *)job.data();
	const int W = jh[1], H = jh[2], S = jh[3], rank = jh[4];
	if ((uint32_t)jh[5] != nmat || S < 1 || S > 4 || rank < 1 || rank > S * S) { std::printf("the job does not belong to this world\n"); return 1; }
	double R[12], minR;
	std::memcpy(R, job.data() + 24, 96); std::memcpy(&minR, job.data() + 120, 8);
	std::vector<Mat> mats(nmat);
	size_t jo = 128;
	for (uint32_t i = 0; i < nmat; i++) {
		if (jo + 12 > job.size()) { std::printf("job cut short\n"); return 1; }
		const int32_t *m = (const int32_t *)(job.data() + jo); jo += 12;
		mats[i].casts = m[0]; mats[i].aw = m[1]; mats[i].ah = m[2]; mats[i].alpha = (m[1] > 0 && m[2] > 0) ? job.data() + jo : NULL;
		jo += (size_t)std::max(m[1], 0) * (size_t)std::max(m[2], 0);
		if (jo > job.size()) { std::printf("job cut short\n"); return 1; }
	}
	Ws = W * S; Hs = H * S;
	std::vector<short> g((size_t)Ws * Hs, (short)-1);		// 65535
	grid = g.data();
	std::printf("grid %d x %d (%d x %d sub-cells per texel, rank %d), placements %u\n", Ws, Hs, S, S, rank, ninst); std::fflush(stdout);
	std::atomic<uint32_t> next(0);
	std::atomic<uint32_t> nSmall(0), nUsed(0);
	const unsigned nt = std::max(1u, std::thread::hardware_concurrency());
	std::vector<std::thread> pool;
	for (unsigned t = 0; t < nt; t++) pool.emplace_back([&]() {
		std::vector<double> sv;
		long long tris = 0, cells = 0;
		for (;;) {
			const uint32_t ii = next.fetch_add(1);
			if (ii >= ninst) break;
			const Inst &in = insts[ii]; const Mesh &me = meshes[in.mesh];
			const double cu = R[0] * in.c[0] + R[1] * in.c[1] + R[2] * in.c[2] + R[3], cv = R[4] * in.c[0] + R[5] * in.c[1] + R[6] * in.c[2] + R[7];
			const double rr = (double)in.r * std::sqrt(R[0] * R[0] + R[1] * R[1] + R[2] * R[2]);
			if (cu + rr < 0.0 || cv + rr < 0.0 || cu - rr > (double)W || cv - rr > (double)H) continue;
			if ((double)in.r < minR) { nSmall++; continue; }
			nUsed++;
			// mesh corner -> sun space, in sub-cells
			double T[12];
			for (int r = 0; r < 3; r++) {
				for (int c = 0; c < 3; c++) T[r * 4 + c] = R[r * 4 + 0] * in.m[c] + R[r * 4 + 1] * in.m[4 + c] + R[r * 4 + 2] * in.m[8 + c];
				T[r * 4 + 3] = R[r * 4 + 0] * in.m[3] + R[r * 4 + 1] * in.m[7] + R[r * 4 + 2] * in.m[11] + R[r * 4 + 3];
			}
			sv.resize((size_t)me.nv * 3);
			for (uint32_t v = 0; v < me.nv; v++) {
				const float *x = (!hasCard.empty() && hasCard[me.fv + v]) ? &cardXYZ[(size_t)(me.fv + v) * 3] : verts[me.fv + v].xyz;
				sv[v * 3 + 0] = (T[0] * x[0] + T[1] * x[1] + T[2] * x[2] + T[3]) * S;
				sv[v * 3 + 1] = (T[4] * x[0] + T[5] * x[1] + T[6] * x[2] + T[7]) * S;
				sv[v * 3 + 2] = T[8] * x[0] + T[9] * x[1] + T[10] * x[2] + T[11];
			}
			for (uint32_t s = me.lfs[0]; s < me.lfs[0] + me.lns[0]; s++) {
				const Sub &sb = subs[s];
				if (sb.mat >= nmat || !mats[sb.mat].casts) continue;
				const Mat *am = mats[sb.mat].alpha ? &mats[sb.mat] : NULL;
				const uint32_t *ix = indexes + me.fi + sb.fi;
				for (uint32_t k = 0; k + 2 < sb.ni; k += 3) {
					double p[3][3]; float uv[3][2];
					for (int c = 0; c < 3; c++) {
						const uint32_t v = ix[k + c];
						p[c][0] = sv[v * 3]; p[c][1] = sv[v * 3 + 1]; p[c][2] = sv[v * 3 + 2];
						uv[c][0] = verts[me.fv + v].st[0]; uv[c][1] = verts[me.fv + v].st[1];
					}
					raster(p, uv, am, cells); tris++;
				}
			}
		}
		nTris += tris; nCells += cells;
	});
	for (auto &t : pool) t.join();
	std::printf("placements used %u, too small %u, triangles %lld, sub-cells written %lld M\n", nUsed.load(), nSmall.load(), nTris.load(), nCells.load() / 1000000); std::fflush(stdout);
	// texel = rank-th smallest of its sub-cells
	const bool layers = layersArg;
	const int unit3 = (int)std::ceil(3.0 * std::sqrt(R[8] * R[8] + R[9] * R[9] + R[10] * R[10]) * 65535.0);		// 3 units in depth steps
	std::vector<uint16_t> out((size_t)W * H * (layers ? 2 : 1));
	std::atomic<int> row(0);
	pool.clear();
	for (unsigned t = 0; t < nt; t++) pool.emplace_back([&]() {
		uint16_t v[16];
		for (;;) {
			const int y = row.fetch_add(1);
			if (y >= H) break;
			for (int x = 0; x < W; x++) {
				int n = 0;
				for (int b = 0; b < S; b++) for (int a = 0; a < S; a++) v[n++] = (uint16_t)grid[(size_t)(y * S + b) * Ws + (x * S + a)];
				if (layers) {
					std::sort(v, v + n);
					int big = 0, second = 0, at = -1;
					for (int k = 0; k + 1 < n; k++) {
						const int gp = (int)v[k + 1] - (int)v[k];
						if (gp > big) { second = big; big = gp; at = k; } else if (gp > second) second = gp;
					}
					const size_t o2 = ((size_t)y * W + x) * 2;
					if (at >= 0 && big > unit3 && big >= 4 * second) {
						const int cov = ((at + 1) * 15 + n / 2) / n;
						const int delta = v[n - 1] == 65535 ? 4095 : std::min((int)v[n - 1] - (int)v[at], 4094);
						out[o2] = v[at]; out[o2 + 1] = cov >= 15 ? (uint16_t)65535 : (uint16_t)((delta << 4) | cov);
					} else {
						out[o2] = v[n / 2]; out[o2 + 1] = 65535;
					}
					continue;
				}
				std::nth_element(v, v + (rank - 1), v + n);
				out[(size_t)y * W + x] = v[rank - 1];
			}
		}
	});
	for (auto &t : pool) t.join();
	FILE *f = std::fopen(argv[3], "wb");
	if (!f || std::fwrite(out.data(), 2, out.size(), f) != out.size()) { std::printf("cannot write %s\n", argv[3]); return 1; }
	std::fclose(f);
	std::printf("written %s\n", argv[3]);
	return 0;
}
