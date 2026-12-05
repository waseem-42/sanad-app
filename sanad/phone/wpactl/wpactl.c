/* wpactl: tiny wpa_supplicant control client for the phone (no wpa_cli on stock Samsung Android 10).
 * Usage (as root):  wpactl <command...>        e.g.  wpactl PING   /   wpactl SET ps 0
 * Talks to /data/vendor/wifi/wpa/sockets/wlan0 and prints the reply. No libc: raw ARM EABI syscalls, so it builds
 * with plain clang + lld on Windows (see build.sh). 32-bit ARM runs on both the J6 and the A7. */

#define AF_UNIX 1
#define SOCK_DGRAM 2
#define SOL_SOCKET 1
#define SO_RCVTIMEO 20

#define NR_exit 1
#define NR_write 4
#define NR_close 6
#define NR_unlink 10
#define NR_chmod 15
#define NR_getpid 20
#define NR_socket 281
#define NR_bind 282
#define NR_sendto 290
#define NR_recvfrom 292
#define NR_setsockopt 294

static long sys(long n, long a, long b, long c, long d, long e, long f) {
  register long r0 asm("r0") = a, r1 asm("r1") = b, r2 asm("r2") = c, r3 asm("r3") = d, r4 asm("r4") = e,
                r5 asm("r5") = f, r7 asm("r7") = n;
  asm volatile("svc 0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7) : "memory");
  return r0;
}

struct sockaddr_un { unsigned short family; char path[108]; };
struct timeval { long sec, usec; };

static int len(const char *s) { int n = 0; while (s[n]) n++; return n; }
static void put(const char *s) { sys(NR_write, 1, (long)s, len(s), 0, 0, 0); }
static void setpath(struct sockaddr_un *a, const char *p) {
  int i = 0; a->family = AF_UNIX; for (; p[i] && i < 107; i++) a->path[i] = p[i]; a->path[i] = 0;
}

static const char SERVER[] = "/data/vendor/wifi/wpa/sockets/wlan0";

int main(int argc, char **argv) {
  if (argc < 2) { put("usage: wpactl <command...>\n"); return 2; }
  char cmd[512]; int n = 0;
  for (int i = 1; i < argc; i++) {
    for (const char *p = argv[i]; *p && n < 500; p++) cmd[n++] = *p;
    if (i + 1 < argc && n < 500) cmd[n++] = ' ';
  }

  /* local socket for the reply: /data/vendor/wifi/wpa/sockets/sanad-<pid> */
  struct sockaddr_un me = {0}, srv = {0};
  char lp[64] = "/data/vendor/wifi/wpa/sockets/sanad-"; int k = len(lp);
  long pid = sys(NR_getpid, 0, 0, 0, 0, 0, 0); char d[12]; int m = 0;
  do { d[m++] = '0' + pid % 10; pid /= 10; } while (pid);
  while (m) lp[k++] = d[--m]; lp[k] = 0;
  setpath(&me, lp); setpath(&srv, SERVER);

  long s = sys(NR_socket, AF_UNIX, SOCK_DGRAM, 0, 0, 0, 0);
  if (s < 0) { put("socket failed\n"); return 1; }
  sys(NR_unlink, (long)lp, 0, 0, 0, 0, 0);
  if (sys(NR_bind, s, (long)&me, sizeof me, 0, 0, 0) < 0) { put("bind failed\n"); return 1; }
  sys(NR_chmod, (long)lp, 0777, 0, 0, 0, 0);   /* the supplicant runs as uid wifi and must be able to write back */
  struct timeval tv = {3, 0};
  sys(NR_setsockopt, s, SOL_SOCKET, SO_RCVTIMEO, (long)&tv, sizeof tv, 0);
  if (sys(NR_sendto, s, (long)cmd, n, 0, (long)&srv, sizeof srv) < 0) {
    put("send failed\n"); sys(NR_unlink, (long)lp, 0, 0, 0, 0, 0); return 1;
  }
  char buf[4096]; long r;
  /* skip unsolicited event messages ("<3>CTRL-EVENT-...") */
  do { r = sys(NR_recvfrom, s, (long)buf, sizeof buf - 1, 0, 0, 0); } while (r > 0 && buf[0] == '<');
  sys(NR_unlink, (long)lp, 0, 0, 0, 0, 0);
  sys(NR_close, s, 0, 0, 0, 0, 0);
  if (r <= 0) {
    char e[12]; int j = 0; long v = -r;
    do { e[j++] = '0' + v % 10; v /= 10; } while (v);
    put("no reply, errno ");
    while (j) { char c[2] = {e[--j], 0}; put(c); }
    put("\n");
    return 1;
  }
  buf[r] = 0; put(buf);
  if (buf[r - 1] != '\n') put("\n");
  return 0;
}

/* entry point without libc: argc/argv come from the initial stack */
__attribute__((naked, noreturn)) void _start(void) {
  asm volatile(
      "ldr r0, [sp]\n"
      "add r1, sp, #4\n"
      "bic sp, sp, #7\n"
      "bl main\n"
      "mov r7, #1\n"
      "svc 0\n");
}
