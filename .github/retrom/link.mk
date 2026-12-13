# Extend the upstream linker recipe, keeping the core and bridge compilation owned by this fork.
LDFLAGS := $(filter-out --no-heap-copy,$(LDFLAGS))
LDFLAGS := $(subst -s ASYNCIFY_STACK_SIZE=8192,-s ASYNCIFY_STACK_SIZE=65536,$(LDFLAGS))
LDFLAGS += -s ENVIRONMENT=web,worker,node -s ERROR_ON_UNDEFINED_SYMBOLS=1 -Wl,--wrap=retro_load_game
LDFLAGS += -s ASYNCIFY_IMPORTS=wasi_snapshot_preview1.fd_read
RARCH_OBJ += /work/.cache/content-load.o
