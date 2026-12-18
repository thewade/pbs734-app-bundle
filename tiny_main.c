/* Tiny interpreter executable for a per-venv Python.app: links the install's
 * libpython instead of carrying a 17 MB static copy. */
#include <Python.h>
int main(int argc, char **argv) { return Py_BytesMain(argc, argv); }
