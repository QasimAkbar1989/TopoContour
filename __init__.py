def classFactory(iface):
    from .plugin import TopoContourPlugin
    return TopoContourPlugin(iface)
