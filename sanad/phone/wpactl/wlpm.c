/* wlpm: read / set the Broadcom Wi-Fi power-management mode (WLC_GET_PM / WLC_SET_PM) on wlan0.
 * Usage (as root):  wlpm        -> prints the mode       wlpm 0  -> PM off (no power save)
 * Modes: 0 = off (always awake, lowest latency), 1 = max power save, 2 = fast power save (Samsung's default).
 * Samsung's bcmdhd ignores the normal nl80211 "power save off" (SUPPORT_PM2_ONLY), so this sends the dongle
 * ioctl directly, like Broadcom's `wl PM 0`. 64-bit ARM (the J6 kernel is arm64): no compat ioctl translation.
 * No libc: raw aarch64 syscalls, built with plain clang + lld (see build.sh). */

typedef unsigned int u32;
typedef unsigned long u64;

#define NR_ioctl 29
#define NR_write 64
#define NR_exit 93
#define NR_socket 198

#define AF_INET 2
#define SOCK_DGRAM 2
#define SIOCDEVPRIVATE 0x89F0
#define WLC_GET_PM 85
#define WLC_SET_PM 86

static long sys(long n, long a, long b, long c) {
  register long x0 asm("x0") = a, x1 asm("x1") = b, x2 asm("x2") = c, x8 asm("x8") = n;
  asm volatile("svc 0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x8) : "memory");
  return x0;
}

struct wl_ioctl { u32 cmd; void *buf; u32 len; unsigned char set; u32 used; u32 needed; u32 driver; };
struct ifreq { char name[16]; void *data; char pad[16]; };

static int len(const char *s) { int n = 0; while (s[n]) n++; return n; }
static void put(const char *s) { sys(NR_write, 1, (long)s, len(s)); }
static void num(long v) {
  char d[24]; int j = 0; if (v < 0) { put("-"); v = -v; }
  do { d[j++] = '0' + v % 10; v /= 10; } while (v);
  while (j) { char c[2] = {d[--j], 0}; put(c); }
}

static long wl(long s, u32 cmd, u32 *val, int set) {
  struct wl_ioctl io = {0};
  struct ifreq ifr = {0};
  io.cmd = cmd; io.buf = val; io.len = 4; io.set = set; io.driver = 0;   /* not DHD_IOCTL_MAGIC = dongle ioctl */
  const char *n = "wlan0"; for (int i = 0; n[i]; i++) ifr.name[i] = n[i];
  ifr.data = &io;
  return sys(NR_ioctl, s, SIOCDEVPRIVATE, (long)&ifr);
}

int main(int argc, char **argv) {
  long s = sys(NR_socket, AF_INET, SOCK_DGRAM, 0);
  if (s < 0) { put("socket failed\n"); return 1; }
  u32 v = 0; long r;
  if (argc > 1) {
    v = argv[1][0] - '0';
    r = wl(s, WLC_SET_PM, &v, 1);
    if (r < 0) { put("set failed, errno "); num(-r); put("\n"); return 1; }
  }
  v = 99;
  r = wl(s, WLC_GET_PM, &v, 0);
  if (r < 0) { put("get failed, errno "); num(-r); put("\n"); return 1; }
  put("PM "); num(v); put("\n");
  return 0;
}

__attribute__((naked, noreturn)) void _start(void) {
  asm volatile(
      "ldr x0, [sp]\n"
      "add x1, sp, #8\n"
      "bl main\n"
      "mov x8, #93\n"
      "svc 0\n");
}
