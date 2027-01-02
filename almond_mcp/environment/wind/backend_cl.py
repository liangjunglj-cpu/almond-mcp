"""OpenCL backend (GPU, or any OpenCL device): one fused stream-and-collide kernel per time step.

The kernel is the same algorithm as backend_numba.py, line for line; tests run both on small lattices and
compare. pyopencl (MIT) is an optional dependency: ``almond-mcp[wind]``.
"""
from __future__ import annotations

import numpy as np

from . import lattice as L


def _carr(name: str, values, ctype: str = "int") -> str:
    return f"__constant {ctype} {name}[19] = {{{', '.join(str(v) for v in values)}}};"


def source() -> str:
    w = [f"{v:.17g}f" for v in L.W]
    head = "\n".join([_carr("CX", L.C[:, 0]), _carr("CY", L.C[:, 1]), _carr("CZ", L.C[:, 2]),
                      _carr("OPP", L.OPP), _carr("REFY", L.REFY), _carr("REFZ", L.REFZ), _carr("WQ", w, "float")])
    return head + r"""
#define SOLID 1
#define GROUND 2
#define IDX(x, y, z) ((x) + nx * ((y) + ny * (z)))

static inline float feqd(int q, float rho, float ux, float uy, float uz, float usq) {
    float cu = CX[q] * ux + CY[q] * uy + CZ[q] * uz;
    return WQ[q] * ((rho - 1.0f) + rho * (3.0f * cu + 4.5f * cu * cu - 1.5f * usq));
}

static inline void moments(__global const float* f, int m, int N, float* rho, float* ux, float* uy, float* uz) {
    float r = 1.0f, jx = 0.0f, jy = 0.0f, jz = 0.0f;
    for (int q = 0; q < 19; q++) { float v = f[q * N + m]; r += v; jx += v * CX[q]; jy += v * CY[q]; jz += v * CZ[q]; }
    *rho = r; *ux = jx / r; *uy = jy / r; *uz = jz / r;
}

__kernel void init_eq(__global float* f, __global const uchar* flags, __global const float* uin,
                      const int nx, const int ny, const int nz) {
    int x = get_global_id(0), y = get_global_id(1), z = get_global_id(2);
    int N = nx * ny * nz, n = IDX(x, y, z);
    float ux = 0.0f, uy = 0.0f, uz = 0.0f;
    if (!(flags[n] & SOLID)) { int k = (z * ny + y) * 3; ux = uin[k]; uy = uin[k + 1]; uz = uin[k + 2]; }
    float usq = ux * ux + uy * uy + uz * uz;
    for (int q = 0; q < 19; q++) f[q * N + n] = feqd(q, 1.0f, ux, uy, uz, usq);
}

__kernel void lbm_step(__global const float* fa, __global float* fb, __global const uchar* flags,
                   __global const float* lmix, __global const float* cwall, __global const float* uin,
                   const int nx, const int ny, const int nz, const float tau0, const float fx,
                   const int xmode, const int ymode, const int zbot, const int ztop, const float umax) {
    int x = get_global_id(0), y = get_global_id(1), z = get_global_id(2);
    int N = nx * ny * nz, n = IDX(x, y, z);
    if (flags[n] & SOLID) return;

    if (xmode == 0 && (x == 0 || x == nx - 1)) {
        // inlet (velocity) / outlet (pressure): equilibrium at the boundary value plus the neighbour's
        // non-equilibrium part (Guo, Zheng & Shi 2002), on post-collision populations
        int m = IDX(x == 0 ? 1 : nx - 2, y, z);
        float r1, u1x, u1y, u1z;
        moments(fa, m, N, &r1, &u1x, &u1y, &u1z);
        float rb, ubx, uby, ubz;
        if (flags[m] & SOLID) { r1 = 1.0f; u1x = u1y = u1z = 0.0f; }
        if (x == 0) { int k = (z * ny + y) * 3; rb = r1; ubx = uin[k]; uby = uin[k + 1]; ubz = uin[k + 2]; }
        else { rb = 1.0f; ubx = u1x; uby = u1y; ubz = u1z; }
        float us1 = u1x * u1x + u1y * u1y + u1z * u1z, usb = ubx * ubx + uby * uby + ubz * ubz;
        for (int q = 0; q < 19; q++) {
            float neq = (flags[m] & SOLID) ? 0.0f : fa[q * N + m] - feqd(q, r1, u1x, u1y, u1z, us1);
            fb[q * N + n] = feqd(q, rb, ubx, uby, ubz, usb) + neq;
        }
        return;
    }

    float fl[19];
    float rho = 1.0f, jx = 0.0f, jy = 0.0f, jz = 0.0f;
    for (int q = 0; q < 19; q++) {
        int sx = x - CX[q], sy = y - CY[q], sz = z - CZ[q], qq = q, bb = 0;
        if (sx < 0 || sx >= nx) sx = (sx + nx) % nx;                     // periodic x (in/out cells never pull)
        if (sy < 0 || sy >= ny) {
            if (ymode == 2) sy = (sy + ny) % ny;
            else if (ymode == 0) { qq = REFY[qq]; sy = y; }
            else bb = 1;
        }
        if (sz < 0) { if (zbot == 0) { qq = REFZ[qq]; sz = z; } else bb = 1; }
        else if (sz >= nz) { if (ztop == 0) { qq = REFZ[qq]; sz = z; } else bb = 1; }
        float v = 0.0f;
        if (!bb) {
            int m = IDX(sx, sy, sz);
            uchar fm = flags[m];
            if (fm & SOLID) {
                if ((fm & GROUND) && CZ[q] == 1) {                      // up out of rough ground: specular
                    int m2 = IDX(sx, sy, z);
                    if (flags[m2] & SOLID) bb = 1; else v = fa[REFZ[qq] * N + m2];
                } else bb = 1;
            } else v = fa[qq * N + m];
        }
        if (bb) v = fa[OPP[q] * N + n];
        fl[q] = v; rho += v; jx += v * CX[q]; jy += v * CY[q]; jz += v * CZ[q];
    }

    // forces: ABL driving force along x, log-law wall stress on cells resting on rough ground
    float Fx = fx, Fy = 0.0f, Fz = 0.0f;
    float cw = cwall[n];
    if (cw > 0.0f) {
        float hx = jx / rho, hy = jy / rho, uh = sqrt(hx * hx + hy * hy);
        Fx -= cw * rho * uh * hx; Fy -= cw * rho * uh * hy;
    }
    float ux = (jx + 0.5f * Fx) / rho, uy = (jy + 0.5f * Fy) / rho, uz = (jz + 0.5f * Fz) / rho;
    float usq = ux * ux + uy * uy + uz * uz;
    if (usq > umax * umax) { float s = umax / sqrt(usq); ux *= s; uy *= s; uz *= s; usq = umax * umax; }

    // non-equilibrium stress
    float pxx = 0, pyy = 0, pzz = 0, pxy = 0, pxz = 0, pyz = 0;
    for (int q = 0; q < 19; q++) {
        float d = fl[q] - feqd(q, rho, ux, uy, uz, usq);
        float cx = CX[q], cy = CY[q], cz = CZ[q];
        pxx += cx * cx * d; pyy += cy * cy * d; pzz += cz * cz * d;
        pxy += cx * cy * d; pxz += cx * cz * d; pyz += cy * cz * d;
    }
    float Pi = sqrt(pxx * pxx + pyy * pyy + pzz * pzz + 2.0f * (pxy * pxy + pxz * pxz + pyz * pyz));
    float l = lmix[n];
    float tau = 0.5f * (tau0 + sqrt(tau0 * tau0 + 18.0f * 1.41421356f * l * l * Pi / rho));
    float om = 1.0f / tau;
    const float t3 = 1.0f / 3.0f;
    for (int q = 0; q < 19; q++) {
        float cx = CX[q], cy = CY[q], cz = CZ[q];
        float reg = 4.5f * WQ[q] * ((cx * cx - t3) * pxx + (cy * cy - t3) * pyy + (cz * cz - t3) * pzz
                                    + 2.0f * (cx * cy * pxy + cx * cz * pxz + cy * cz * pyz))
                    - 1.5f * WQ[q] * (cx * Fx + cy * Fy + cz * Fz);   // first moment of f_neq is -F/2 (Guo)
        float cu = cx * ux + cy * uy + cz * uz;
        float S = WQ[q] * (3.0f * ((cx - ux) * Fx + (cy - uy) * Fy + (cz - uz) * Fz)
                           + 9.0f * cu * (cx * Fx + cy * Fy + cz * Fz));
        fb[q * N + n] = feqd(q, rho, ux, uy, uz, usq) + (1.0f - om) * reg + (1.0f - 0.5f * om) * S;
    }
}

__kernel void sample(__global const float* f, __global const int* idx, __global float4* out, const int N, const int M) {
    int i = get_global_id(0);
    if (i >= M) return;
    float r, ux, uy, uz;
    moments(f, idx[i], N, &r, &ux, &uy, &uz);
    out[i] = (float4)(ux, uy, uz, r);
}

__kernel void accumulate(__global const float* f, __global const int* idx, __global float4* acc, const int N, const int M) {
    int i = get_global_id(0);
    if (i >= M) return;
    float r, ux, uy, uz;
    moments(f, idx[i], N, &r, &ux, &uy, &uz);
    float4 a = acc[i];
    acc[i] = (float4)(a.x + ux, a.y + uy, a.z + uz, a.w + ux * ux + uy * uy + uz * uz);
}
"""


def devices() -> list[dict]:
    """OpenCL devices on this machine, GPUs first, largest memory first. Empty without pyopencl."""
    try:
        import pyopencl as cl
    except ImportError:
        return []
    out = []

    def ask(question):
        """A broken driver says so with any exception. It must not hide the cards that work."""
        try:
            return question()
        except Exception:  # noqa: BLE001
            return None

    for p in ask(cl.get_platforms) or []:                         # None: no ICD loader
        for d in ask(p.get_devices) or []:
            found = ask(lambda: {"platform": p.name.strip(), "name": d.name.strip(), "memory_mb": int(d.global_mem_size // 2**20),
                                 "gpu": bool(d.type & cl.device_type.GPU), "max_alloc_mb": int(d.max_mem_alloc_size // 2**20)})
            if found:                                             # integrated GPUs share system memory
                out.append({**found, "integrated": bool(ask(lambda: d.host_unified_memory)), "_device": d})
    # discrete GPUs first (their own memory is far faster), then integrated GPUs, then CPUs
    out.sort(key=lambda d: (not d["gpu"], d["integrated"], -d["memory_mb"]))
    return out


class OpenCLBackend:
    kind = "opencl"

    def __init__(self, setup: L.Setup, device=None):
        import pyopencl as cl
        setup.validate()
        self.cl = cl
        self.setup = setup
        devs = devices()
        if device is None:
            if not devs:
                raise RuntimeError("No OpenCL device found")
            device = devs[0]
        self.device_info = {k: v for k, v in device.items() if not k.startswith("_")}
        dev = device["_device"]
        need = setup.bytes_needed()
        if need > dev.global_mem_size * 0.75:
            raise MemoryError(f"The lattice needs {need / 2**30:.1f} GB; {device['name']} has "
                              f"{dev.global_mem_size / 2**30:.1f} GB. Choose a coarser resolution.")
        if setup.cells * 19 * 4 > dev.max_mem_alloc_size:
            raise MemoryError(f"One population buffer ({setup.cells * 76 / 2**30:.2f} GB) is larger than the device's "
                              f"largest allocation ({dev.max_mem_alloc_size / 2**30:.2f} GB). Choose a coarser resolution.")
        self.ctx = cl.Context([dev])
        self.queue = cl.CommandQueue(self.ctx)
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.prg = cl.Program(self.ctx, source()).build(options=["-cl-fast-relaxed-math"])
        self.k_init, self.k_step, self.k_sample, self.k_acc = (cl.Kernel(self.prg, n) for n in
                                                               ("init_eq", "lbm_step", "sample", "accumulate"))
        mf = cl.mem_flags
        nz, ny, nx = setup.shape
        self.N = setup.cells
        self.gsize = (nx, ny, nz)
        self.fa = cl.Buffer(self.ctx, mf.READ_WRITE, size=self.N * 19 * 4)
        self.fb = cl.Buffer(self.ctx, mf.READ_WRITE, size=self.N * 19 * 4)
        self.flags = cl.Buffer(self.ctx, mf.READ_ONLY | mf.COPY_HOST_PTR, hostbuf=setup.flags.ravel())
        self.lmix = cl.Buffer(self.ctx, mf.READ_ONLY | mf.COPY_HOST_PTR, hostbuf=setup.lmix.ravel())
        self.cwall = cl.Buffer(self.ctx, mf.READ_ONLY | mf.COPY_HOST_PTR, hostbuf=setup.cwall.ravel())
        self.uin = cl.Buffer(self.ctx, mf.READ_ONLY | mf.COPY_HOST_PTR, hostbuf=setup.uin.ravel())
        self._sets: dict[str, tuple] = {}
        self.steps = 0
        self.init_equilibrium()

    @property
    def label(self) -> str:
        return f"OpenCL - {self.device_info['name']}"

    def init_equilibrium(self) -> None:
        nz, ny, nx = self.setup.shape
        for f in (self.fa, self.fb):          # both: solid cells are never stepped, and new memory can hold anything
            self.k_init(self.queue, self.gsize, None, f, self.flags, self.uin, np.int32(nx), np.int32(ny), np.int32(nz))
        self.queue.finish()
        self.steps = 0

    def set_inlet(self, uin: np.ndarray) -> None:
        self.setup.uin = np.ascontiguousarray(uin, dtype=np.float32)
        self.cl.enqueue_copy(self.queue, self.uin, self.setup.uin.ravel())

    def step(self, count: int = 1) -> None:
        s = self.setup
        nz, ny, nx = s.shape
        k = self.k_step
        tail = (np.int32(nx), np.int32(ny), np.int32(nz), np.float32(s.tau0), np.float32(s.fx), np.int32(s.xmode),
                np.int32(s.ymode), np.int32(s.zbot), np.int32(s.ztop), np.float32(s.umax))
        for _ in range(int(count)):
            k(self.queue, self.gsize, None, self.fa, self.fb, self.flags, self.lmix, self.cwall, self.uin, *tail)
            self.fa, self.fb = self.fb, self.fa
            self.steps += 1
        # no finish(): the queue is in order, and every read-back (enqueue_copy) blocks until the steps are done

    def sync(self) -> None:
        self.queue.finish()

    def _idx_set(self, name: str, idx: np.ndarray):
        cl = self.cl
        idx = np.ascontiguousarray(idx, dtype=np.int32).ravel()
        cur = self._sets.get(name)
        if cur is None or cur[0] != idx.size or not np.array_equal(cur[3], idx):
            if cur is not None:
                cur[1].release(); cur[2][0].release(); cur[2][1].release()
            mf = cl.mem_flags
            ib = cl.Buffer(self.ctx, mf.READ_ONLY | mf.COPY_HOST_PTR, hostbuf=idx)
            ob = cl.Buffer(self.ctx, mf.READ_WRITE, size=max(1, idx.size) * 16)
            ab = cl.Buffer(self.ctx, mf.READ_WRITE, size=max(1, idx.size) * 16)
            cl.enqueue_fill_buffer(self.queue, ab, np.float32(0), 0, max(1, idx.size) * 16)
            self._sets[name] = cur = (idx.size, ib, (ob, ab), idx, [0])
        return cur

    def sample(self, idx: np.ndarray, name: str = "_") -> np.ndarray:
        """(M, 4) = ux, uy, uz, rho at flat cell indices."""
        m, ib, (ob, _), _, _ = self._idx_set(name, idx)
        out = np.empty((m, 4), np.float32)
        if m:
            self.k_sample(self.queue, (m,), None, self.fa, ib, ob, np.int32(self.N), np.int32(m))
            self.cl.enqueue_copy(self.queue, out, ob)
        return out

    def accumulate(self, idx: np.ndarray, name: str) -> None:
        m, ib, (_, ab), _, count = self._idx_set(name, idx)
        if m:
            self.k_acc(self.queue, (m,), None, self.fa, ib, ab, np.int32(self.N), np.int32(m))
        count[0] += 1

    def read_accumulated(self, name: str) -> tuple[np.ndarray, int]:
        """(sum of (ux, uy, uz, |u|^2), number of samples) since the last reset."""
        if name not in self._sets:
            return np.zeros((0, 4), np.float32), 0
        m, _, (_, ab), _, count = self._sets[name]
        out = np.empty((m, 4), np.float32)
        if m:
            self.cl.enqueue_copy(self.queue, out, ab)
        return out, count[0]

    def reset_accumulated(self, name: str) -> None:
        cur = self._sets.get(name)
        if cur is not None:
            self.cl.enqueue_fill_buffer(self.queue, cur[2][1], np.float32(0), 0, max(1, cur[0]) * 16)
            cur[4][0] = 0

    def populations(self) -> np.ndarray:
        """All populations (19, nz, ny, nx), deviation form - for tests and small lattices only."""
        nz, ny, nx = self.setup.shape
        out = np.empty(self.N * 19, np.float32)
        self.cl.enqueue_copy(self.queue, out, self.fa)
        return out.reshape(19, nz, ny, nx)

    def close(self) -> None:
        for b in ("fa", "fb", "flags", "lmix", "cwall", "uin"):
            buf = getattr(self, b, None)
            if buf is not None:
                buf.release()
        for _, ib, (ob, ab), _, _ in self._sets.values():
            ib.release(); ob.release(); ab.release()
        self._sets.clear()
