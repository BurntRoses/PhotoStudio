"""Consumed features can be released without changing the original network."""
import weakref

import pytest


def original_forward(model, image):
    """Original encoder/skip/decoder equations, with the original live features."""
    e1_in = model.patch_embed(image)
    e1 = model.encoder_level1(e1_in)
    e2_in = model.down1_2(e1)
    e2 = model.encoder_level2(e2_in)
    e3_in = model.down2_3(e2)
    e3 = model.encoder_level3(e3_in)
    e4_in = model.down3_4(e3)
    latent = model.latent(e4_in)
    import torch
    d3_in = model.reduce_chan_level3(torch.cat([model.up4_3(latent), e3], 1))
    d3 = model.decoder_level3(d3_in)
    d2_in = model.reduce_chan_level2(torch.cat([model.up3_2(d3), e2], 1))
    d2 = model.decoder_level2(d2_in)
    d1_in = torch.cat([model.up2_1(d2), e1], 1)
    d1 = model.decoder_level1(d1_in)
    refined = model.refinement(d1)
    if model.dual_pixel_task:
        return model.output(refined + model.skip_conv(e1_in))
    return model.output(refined) + image


@pytest.mark.parametrize('dual_pixel', [False, True])
@pytest.mark.parametrize('normalization', ['WithBias', 'BiasFree'])
def test_inference_and_gradients_match_original_equations(dual_pixel, normalization):
    torch = pytest.importorskip('torch')
    from photorecipelab.restormer_arch import Restormer
    previous = torch.get_num_threads()
    torch.set_num_threads(2)
    try:
        torch.manual_seed(418)
        model = Restormer(inp_channels=6 if dual_pixel else 3, dim=8,
            num_blocks=[1, 1, 1, 1], num_refinement_blocks=1, heads=[1, 1, 2, 4],
            LayerNorm_type=normalization, dual_pixel_task=dual_pixel)
        image = torch.rand(1, 6 if dual_pixel else 3, 48, 56)
        with torch.inference_mode():
            expected = original_forward(model, image)
            actual = model(image)
        torch.testing.assert_close(actual, expected, rtol=0, atol=0)
        model.zero_grad(set_to_none=True)
        original_forward(model, image).square().mean().backward()
        gradients = {name: p.grad.clone() for name, p in model.named_parameters()}
        model.zero_grad(set_to_none=True)
        model(image).square().mean().backward()
        for name, parameter in model.named_parameters():
            torch.testing.assert_close(parameter.grad, gradients[name], rtol=0, atol=0)
    finally:
        torch.set_num_threads(previous)


def test_inference_releases_encoder_decoder_features_after_last_use():
    torch = pytest.importorskip('torch')
    from photorecipelab.restormer_arch import Restormer
    previous = torch.get_num_threads()
    torch.set_num_threads(2)
    handles = []
    try:
        model = Restormer(dim=8, num_blocks=[1, 1, 1, 1],
            num_refinement_blocks=1, heads=[1, 1, 2, 4]).eval()
        refs = {}
        for name in ['patch_embed', 'down1_2', 'down2_3', 'down3_4',
                     'encoder_level1', 'encoder_level2', 'encoder_level3',
                     'latent', 'decoder_level3', 'decoder_level2']:
            def capture(module, args, output, name=name):
                refs[name] = weakref.ref(output)
            handles.append(getattr(model, name).register_forward_hook(capture))
        def check(module, args):
            assert refs and all(ref() is None for ref in refs.values())
        handles.append(model.refinement.register_forward_pre_hook(check))
        with torch.inference_mode():
            assert model(torch.rand(1, 3, 48, 56)).shape == (1, 3, 48, 56)
    finally:
        for handle in handles:
            handle.remove()
        torch.set_num_threads(previous)
