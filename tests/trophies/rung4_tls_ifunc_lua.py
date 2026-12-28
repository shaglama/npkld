#!/usr/bin/env python3
"""Target Ladder Rung 4: 8-thread TLS + IFUNC + dlopen + Lua (-E) loading a C module that calls back."""

from concurrent.futures import ThreadPoolExecutor
import glob
import os
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import (
    ROOT, REPOS, NPKLD, AUDIT, NPKCEE, LLVM_BIN,
    make_poison_linker_dir, poisoned_env, run_cmd,
)

LUA_SRC = REPOS / "npkcee/build/suites/lua"


def main():
    with tempfile.TemporaryDirectory() as tmp:
        td = pathlib.Path(tmp)
        pdir = make_poison_linker_dir(td)
        env = poisoned_env(pdir, {"NPKCEE_LLVM": LLVM_BIN, "LLVM_BIN": LLVM_BIN})

        # 1. Build Lua 5.4 with npkcee --ld-path=npkld and -Wl,-E (--export-dynamic)!
        lua_dir = td / "lua"
        lua_dir.mkdir()
        cfiles = [f for f in sorted(glob.glob(str(LUA_SRC / "l*.c")))
                  if not os.path.basename(f).startswith(("ltests", "onelua"))]

        def comp(cf):
            o = str(lua_dir / (os.path.basename(cf)[:-2] + ".o"))
            r = run_cmd([NPKCEE, "-w", "-O2", "-std=gnu99", "-DLUA_USE_LINUX", "-DLUA_COMPAT_5_3",
                         "-c", cf, "-o", o], env=env)
            assert r.returncode == 0, f"lua compile {cf} failed: {r.stderr}"
            return o

        with ThreadPoolExecutor(max_workers=8) as ex:
            objs = list(ex.map(comp, cfiles))

        lua_bin = lua_dir / "lua"
        rl = run_cmd([NPKCEE, f"--ld-path={NPKLD}", "-w", *objs, "-o", str(lua_bin),
                      "-Wl,-E", "-lm", "-ldl"], env=env)
        assert rl.returncode == 0, f"Lua -E link failed: {rl.stderr}"
        assert run_cmd(["python3", AUDIT, str(lua_bin), "--mode", "PieExec", "--arg=-E"], env=env).returncode == 0

        # 2. Build a real Lua C extension shared library calling BACK into Lua's exported symbols!
        mod_c = lua_dir / "cbmod.c"
        mod_c.write_text(r'''
#include "lua.h"
#include "lauxlib.h"

static int l_double_via_callback(lua_State *L) {
    lua_Integer x = luaL_checkinteger(L, 1);
    luaL_checktype(L, 2, LUA_TFUNCTION);
    lua_pushvalue(L, 2);
    lua_pushinteger(L, x * 2);
    lua_call(L, 1, 1);
    return 1;
}

static const luaL_Reg cbmod_funcs[] = {
    {"double_cb", l_double_via_callback},
    {NULL, NULL}
};

int luaopen_cbmod(lua_State *L) {
    luaL_newlib(L, cbmod_funcs);
    return 1;
}
''')
        mod_so = lua_dir / "cbmod.so"
        rm = run_cmd([NPKCEE, f"--ld-path={NPKLD}", "-w", "-O2", "-shared", "-fPIC",
                      f"-I{LUA_SRC}", str(mod_c), "-o", str(mod_so)], env=env)
        assert rm.returncode == 0, f"cbmod.so link failed: {rm.stderr}"
        assert run_cmd(["python3", AUDIT, str(mod_so), "--mode", "SharedDso"], env=env).returncode == 0

        # 3. Run Lua script that dynamically loads cbmod.so and executes a C->Lua->C callback!
        lua_script = f'''
package.cpath = "{lua_dir}/?.so"
local m = require("cbmod")
local res = m.double_cb(21, function(v) return v + 100 end)
assert(res == 142, "expected 142 got " .. tostring(res))
print("LUA_CMOD_CALLBACK_OK:" .. res)
'''
        rr = run_cmd([str(lua_bin), "-e", lua_script], env=env)
        assert rr.returncode == 0 and rr.stdout.strip() == "LUA_CMOD_CALLBACK_OK:142", (
            f"Lua C module callback failed: rc={rr.returncode} out={rr.stdout!r} err={rr.stderr!r}"
        )
        print("  [Rung 4a] Lua 5.4 linked with -E by npkld loaded cbmod.so (linked -shared by npkld) and called back -> 142")

        # 4. Run 8-thread TLS + IFUNC + dlopen verification (via npkcee --ld-path=npkld under poisoned PATH!)
        t8_c = td / "t8.c"
        t8_c.write_text(r'''
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
static __thread int __attribute__((aligned(64))) tls64 = 10;
static int impl_fn(int x) { return x + 7; }
static int res_cnt = 0;
static int (*res_fn(void))(int) { res_cnt++; return impl_fn; }
int my_if(int x) __attribute__((ifunc("res_fn")));
static void *w(void *a) {
    int id = (int)(intptr_t)a;
    if (((uintptr_t)&tls64 % 64) != 0) return (void *)1;
    tls64 += id;
    if (my_if(tls64) != 17 + id) return (void *)2;
    return NULL;
}
int main(void) {
    pthread_t th[8];
    for (int i = 0; i < 8; i++) pthread_create(&th[i], NULL, w, (void *)(intptr_t)i);
    for (int i = 0; i < 8; i++) { void *r = NULL; pthread_join(th[i], &r); if (r) return 1; }
    if (res_cnt != 1) return 2;
    printf("T8_IFUNC_TLS_OK\n");
    return 0;
}
''')
        t8_o = td / "t8.o"
        t8_bin = td / "t8"
        # Use clang -c for __attribute__((ifunc)), then link via npkcee --ld-path=npkld (or direct npkld)!
        assert run_cmd([os.path.join(LLVM_BIN, "clang"), "-fPIE", "-O2", "-c", str(t8_c), "-o", str(t8_o)], env=env).returncode == 0
        assert run_cmd([NPKCEE, f"--ld-path={NPKLD}", str(t8_o), "-pthread", "-o", str(t8_bin)], env=env).returncode == 0
        rt8 = run_cmd([str(t8_bin)], env=env)
        assert rt8.returncode == 0 and rt8.stdout.strip() == "T8_IFUNC_TLS_OK", f"t8 failed: {rt8.returncode} {rt8.stderr}"
        print("  [Rung 4b] 8-thread TLS (align 64) + IFUNC (calls==1) linked by npkld alone passed")

    print("RUNG 4 PASS: 8-thread TLS + IFUNC + dlopen + Lua (-E) C-module callback")


if __name__ == "__main__":
    main()
