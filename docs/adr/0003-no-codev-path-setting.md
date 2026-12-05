# No CODE V install path setting for the server

The server reaches CODE V through its COM registration (`CODEV_PROGID`), which the CODE V installer writes, so it never reads an install path. The user settings in every channel are therefore the idle timeout, the data folder, and an optional install folder used only to build the reference data. A path setting for the engine would suggest that changing it picks a different CODE V version. It would not: the version comes from whichever install last registered COM (`codev-mcp-doctor` reports which one).
