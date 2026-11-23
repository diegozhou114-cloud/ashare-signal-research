"""Render v46 sources with the existing two-worker local renderer."""
import render_primary_v43 as renderer

renderer.PUB = renderer.ROOT/'reports_v3/asr_v46'
renderer.OUT = renderer.ROOT/'data_research/asr_v46/render'


if __name__ == '__main__':
    renderer.run()
