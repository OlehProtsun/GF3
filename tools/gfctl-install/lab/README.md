# R4 isolated side-by-side component check

The hosted Ubuntu 26.04 workflow builds the prior and exact candidate Git revisions with the reviewed hash-locked wheels. It signs and validates both packages with a disposable publisher key. The historical menu comes from a pinned Git blob, with its decompressed bytes checked against the reviewed SHA-256. No fixture binaries or private signing keys are stored in this branch.

The runtime check uses private PID, network, UTS and mount namespaces. It exercises the real signed slot implementation with synthetic admission, including exact approval replay, same-package repeat, rollback, and explicit removal with retained receipts. It checks the unmodified v1 command and menu against a synthetic SQLite baseline, and verifies the installed passive v2 TUI over loopback OpenSSH for the unprivileged runner user.

This component check leaves real installer host admission, the GF3/Nginx runtime, Guard recovery, and a guest reboot unverified. The separate QEMU rehearsal requires the digest-pinned R3 OCI and EF90 synthetic seed, a second read-only fixture medium, and independent guest identity and reboot evidence. Its procedure remains in the reviewed historical lab README at 7bc53e8.
