"""shout custom node type: factory receives the spec node's own keys."""


def make_shout(src="x", dst="out", bang=1):
    def shout(state, ctx=None):
        text = str(state.get(src, ""))
        return {dst: text.upper() + "!" * int(bang)}

    shout.__name__ = "shout_node"
    return shout
