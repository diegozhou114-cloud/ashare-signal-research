"""Render v44 sources with the existing two-worker local renderer."""
import render_primary_v43 as renderer

renderer.PUB = renderer.ROOT/'reports_v3/asr_v44'
renderer.OUT = renderer.ROOT/'data_research/asr_v44/render'


if __name__ == '__main__':
    renderer.run()
