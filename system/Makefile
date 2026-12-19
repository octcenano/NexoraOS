# Makefile de NexoraOS Tools.
PREFIX ?= /usr
LIBDIR ?= $(PREFIX)/lib/nexora
BINDIR ?= $(PREFIX)/bin
UNITDIR ?= $(PREFIX)/lib/systemd/system

install:
	install -d $(DESTDIR)$(LIBDIR) $(DESTDIR)$(BINDIR) $(DESTDIR)$(UNITDIR)
	cp -a sentinel core blueprint app-time cell netwall vault persona privacy \
	      perf doctor guardian lens bridge ramopt tor tuning ebpf security nke \
	      watchdogs session units $(DESTDIR)$(LIBDIR)/
	find $(DESTDIR)$(LIBDIR) -type d -name __pycache__ -prune -exec rm -rf {} +
	find $(DESTDIR)$(LIBDIR) -type f -name '*.pyc' -delete
	find $(DESTDIR)$(LIBDIR) -type f -name 'nexora-*' ! -path '*/units/*' -exec chmod +x {} +
	find $(DESTDIR)$(LIBDIR) -type f -name 'nexora-*' ! -path '*/units/*' -print | while IFS= read -r f; do \
	  rel=$${f#$(DESTDIR)$(LIBDIR)/}; \
	  ln -sfn "$(LIBDIR)/$$rel" "$(DESTDIR)$(BINDIR)/$$(basename "$$f")"; \
	done
	find $(DESTDIR)$(LIBDIR) -type f \( -name '*.service' -o -name '*.timer' \) \
	  -exec install -m 644 -t $(DESTDIR)$(UNITDIR) {} +

test:
	@echo "bateria de validacion: cada CLI con subcomando de estado"
	@bash -c 'set -e; python3 ./sentinel/antivirus/nexora-antivirus status >/dev/null; \
	  bash ./core/nexora-core status >/dev/null; bash ./netwall/nexora-netwall show >/dev/null; \
	  bash ./ramopt/nexora-ramopt status >/dev/null; bash ./tor/nexora-tor status >/dev/null; \
	  bash ./tor/nexora-stealth status >/dev/null; \
	  NEXORA_GUARDIAN_STATE_DIR=$$(mktemp -d) python3 ./security/core/nexora-guardian-core status >/dev/null; \
	  NEXORA_GUARDIAN_STATE_DIR=$$(mktemp -d) python3 ./security/failguard/nexora-failguard status >/dev/null; \
	  NEXORA_GUARDIAN_STATE_DIR=$$(mktemp -d) python3 ./security/crowd/nexora-crowd status >/dev/null; \
	  NEXORA_GUARDIAN_STATE_DIR=$$(mktemp -d) python3 ./security/netshield/nexora-netshield status >/dev/null; echo "OK"'

antivirus-baseline:
	sudo ./sentinel/antivirus/nexora-antivirus baseline --update

ebpf:
	$(MAKE) -C ebpf build

kernel-patches:
	./kernel/fetch-patches.sh

clean:
	rm -f ebpf/*.bpf.o ebpf/vmlinux.h
