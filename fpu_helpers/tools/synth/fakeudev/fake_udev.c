// fake_udev.c - stand-in for libudev inside Vivado 2020.1 on this machine.
//
// After route_design and launch_runs Vivado's WebTalk / registration module
// (libXil_lmgr11.so: XilReg::Utils::GetHostInfo) dlopen()s libudev.so.1 and
// scans the device list.  In this environment that scan dies in
// malloc_usable_size (heap mismatch between Vivado's tcmalloc and the
// libudev code reached through dlopen), and Vivado segfaults *after* the
// router has completed ("tcmalloc: large alloc 0 bytes", hs_err stack
// ... -> udev_enumerate_scan_devices).  An LD_PRELOAD stub does not help
// because the functions are looked up with dlsym() on the dlopen()ed handle.
//
// This library is found first through LD_LIBRARY_PATH and answers every
// lookup with an empty device list; nothing of the design flow depends on
// it.  The function list is the one libXil_lmgr11.so looks up.
//
//   gcc -shared -fPIC -Wl,-soname,libudev.so.1 -o libudev.so.1 fake_udev.c
//   LD_LIBRARY_PATH=validation/fpu/tools/synth/fakeudev vivado ...   (run.sh / run_timing.sh set it)
static char dummy[64];
void *udev_new(void)                                  { return dummy; }
void *udev_unref(void *u)                             { (void)u; return 0; }
void *udev_enumerate_new(void *u)                     { (void)u; return dummy; }
void *udev_enumerate_unref(void *e)                   { (void)e; return 0; }
int   udev_enumerate_add_match_subsystem(void *e, const char *s) { (void)e; (void)s; return 0; }
int   udev_enumerate_scan_devices(void *e)            { (void)e; return 0; }
int   udev_enumerate_scan_subsystems(void *e)         { (void)e; return 0; }
void *udev_enumerate_get_list_entry(void *e)          { (void)e; return 0; }
void *udev_list_entry_get_next(void *l)               { (void)l; return 0; }
const char *udev_list_entry_get_name(void *l)         { (void)l; return 0; }
const char *udev_list_entry_get_value(void *l)        { (void)l; return 0; }
const char *udev_list_entry_get_by_name(void *l, const char *n) { (void)l; (void)n; return 0; }
void *udev_device_new_from_syspath(void *u, const char *p) { (void)u; (void)p; return 0; }
void *udev_device_unref(void *d)                      { (void)d; return 0; }
const char *udev_device_get_devpath(void *d)          { (void)d; return 0; }
const char *udev_device_get_subsystem(void *d)        { (void)d; return 0; }
const char *udev_device_get_devtype(void *d)          { (void)d; return 0; }
const char *udev_device_get_sysname(void *d)          { (void)d; return 0; }
const char *udev_device_get_sysnum(void *d)           { (void)d; return 0; }
const char *udev_device_get_syspath(void *d)          { (void)d; return 0; }
const char *udev_device_get_devnode(void *d)          { (void)d; return 0; }
void *udev_device_get_devlinks_list_entry(void *d)    { (void)d; return 0; }
void *udev_device_get_properties_list_entry(void *d)  { (void)d; return 0; }
