using System;
using System.IO;
using System.Text.Json.Nodes;
using InfiniCrafterLocal.Common.Models;
using InfiniCrafterLocal.Common.VFX;
using Microsoft.Xna.Framework;
using Microsoft.Xna.Framework.Graphics;
using Terraria;

internal static partial class EngineRuntimeChecks
{
    private static void WithProjectileArt(Action<Player, SpriteBatch, Func<int>, Func<int, Vector3[]>> check)
    {
        WithPlayer((owner, _) => WithVfxGeometryQueue((batch, _, count, vertices, _) => {
            using var actors = new NativeActorState();
            using var cache = new BorrowedSpriteCache();
            var system = new InfiniDetachedVfxSystem();
            var oldPixel = Terraria.GameContent.TextureAssets.MagicPixel;
            try
            {
                system.OnWorldUnload();
                Terraria.GameContent.TextureAssets.MagicPixel = CpuTextureAsset(CpuTexture(1, 1));
                foreach (string file in new[] { "trail_root.png", "trail_body.png" })
                    cache.Textures.Add(cache.Publish(Path.Combine(Terraria.Program.SavePath, file)),
                        Activator.CreateInstance(cache.Record, CpuTexture(64, 64), 0f, 0L)!);
                owner.direction = 1; owner.position = new Vector2(300, 300); owner.channel = true;
                check(owner, batch, count, vertices);
            }
            finally { system.OnWorldUnload(); Terraria.GameContent.TextureAssets.MagicPixel = oldPixel; }
        }));
    }

    private static GeneratedItemData ProjectileArtData(string components, string mode = "reuse_item_icon",
        string source = "entity", string pose = "sampled", int extraUpdates = 0, bool itemGrip = true,
        bool tileCollide = false)
    {
        var data = MotionDefinition(components);
        data.SourceMode = "llm";
        data.Visual.SpritePath = Path.Combine(Terraria.Program.SavePath, "trail_root.png");
        data.Visual.RenderSizePx = 64; data.Visual.ForwardAngleDegrees = 0;
        var entity = data.RuntimeProgram.TryGetEntity(data.RuntimeProgram.PrimaryEntityId)!;
        entity.Collision.ExtraUpdates = extraUpdates;
        entity.Collision.TileCollide = tileCollide;
        entity.Visual.AssetMode = mode;
        if (mode == "baked_sprite")
        {
            entity.Visual.SpritePath = Path.Combine(Terraria.Program.SavePath, "trail_body.png");
            entity.Visual.SpriteStatus = "generated";
            entity.Visual.RenderSizePx = 64; entity.Visual.ForwardAngleDegrees = 0;
            entity.Visual.Grip = new ItemGripSpec { NormalizedX = .25, NormalizedY = .75 };
        }
        data.VfxManifest = CurrentBodyTrailManifest(entity.Id);
        var trail = data.VfxManifest.Slots[0].Trail!;
        trail.Pose = pose; trail.Texture!.Source = source;
        var document = JsonNode.Parse(data.ToNetworkJson())!;
        if (!itemGrip) document["visual"]!.AsObject().Remove("grip");
        return FrontHandDefinition(document.ToJsonString());
    }

    private static void ProjectileArtTrailFollowsFinalPose()
    {
        WithProjectileArt((owner, batch, count, vertices) => {
            foreach (int extra in new[] { 0, 2 })
            {
                var data = ProjectileArtData(extra == 0 ? "{}" :
                    """{"rotation":{"mode":"spin","offsetRadians":0,"radiansPerUpdate":0.25}}""", extraUpdates: extra);
                var (host, body) = MotionActor(data, owner, -Vector2.UnitY * 4f);
                Terraria.Main.dedServ = false;
                Vector2 first = default, firstCenter = default;
                for (int tick = 1; tick <= 2; tick++)
                {
                    MaterialClock((ulong)(100 + tick));
                    if (tick == 2) body.velocity = -Vector2.UnitX * 4f;
                    Vector2 sampleCenter = default;
                    // Projectile.Update decrements numUpdates before each AI, ending at -1.
                    for (int step = extra; step >= 0; step--)
                    {
                        body.numUpdates = step - 1;
                        host.AI();
                        sampleCenter = body.Center - Terraria.Main.screenPosition;
                        body.position += body.velocity;
                    }
                    int index = count(); Color light = Color.White;
                    host.PreDraw(ref light);
                    Equal(index + 1 + tick, count(), "spawn and subupdates share one trail sample per world tick");
                    Vector2 expected = extra == 0 ? Vector2.Normalize(body.velocity) : (tick * .75f).ToRotationVector2();
                    AssertVfxNear(expected, BodyForwardFromCpuQueue(batch, index, 0, "body"), "current body angle");
                    AssertVfxNear(expected, BodyForwardFromCpuQueue(batch, index + 1, 0, "trail"), "sampled heading matches body");
                    AssertVfxNear(sampleCenter + body.velocity, VfxVertexCenter(vertices(index)),
                        "drawn body includes the last native position step");
                    AssertVfxNear(sampleCenter, VfxVertexCenter(vertices(index + 1)),
                        "trail records the actual center before native position integration");
                    if (tick == 1) { first = expected; firstCenter = sampleCenter; }
                    else
                    {
                        AssertVfxNear(first, BodyForwardFromCpuQueue(batch, index + 2, 0, "history"),
                            "older sample keeps its own heading");
                        AssertVfxNear(firstCenter, VfxVertexCenter(vertices(index + 2)), "older sample keeps its own center");
                    }
                }
            }
        });
    }

    private static void ProjectileArtGripEndsOnRelease()
    {
        WithProjectileArt((owner, batch, count, vertices) => {
            foreach (string pose in new[] { "sampled", "current" })
            {
                var data = ProjectileArtData("""
                    {"aim":{"source":"initial","turnOwner":false},
                     "attachment":{"window":{"phase":"charging"},"anchor":"front_hand","axisOffsetPx":17,"normalOffsetPx":5},
                     "charge":{"durationTicks":3,"autoReleaseAfterActiveTicks":3},
                     "chargeRelease":{"damageMultiplier":1,"knockbackMultiplier":1,"speedMultiplier":1,"launchSpeed":12,"pauseLifetimeWhileCharging":false}}
                    """, source: pose == "current" ? "item" : "entity", pose: pose);
                var (host, body) = MotionActor(data, owner, Vector2.Zero);
                Terraria.Main.dedServ = false;
                MaterialClock(100); host.AI(); MaterialClock(101); host.AI();
                Equal(false, host.ShouldUpdatePosition(), "last charging tick is attached");
                Equal(true, host.HasFrontHandAttachment, "visual review sees the charging grip");
                AssertVfxNear(new Vector2(17, 5), host.FrontHandAttachmentOffset, "visual review uses the active offset");
                Vector2 hand = body.Center - new Vector2(17, 5) - Terraria.Main.screenPosition;
                int held = count(); Color light = Color.White;
                host.PreDraw(ref light);
                AssertVfxNear(hand, FrontHandQueuedGrip(batch, held, data.Visual.Grip!), "held body grip");
                AssertVfxNear(hand, FrontHandQueuedGrip(batch, held + 1, data.Visual.Grip!), "held trail grip");
                Vector2 launch = body.Center;
                MaterialClock(102); host.AI();
                Equal(true, host.ShouldUpdatePosition(), "release restores free motion");
                Equal(false, host.HasFrontHandAttachment, "visual review sees the released pivot");
                AssertVfxNear(Vector2.Zero, host.FrontHandAttachmentOffset, "released body has no residual offset");
                AssertVfxNear(Vector2.UnitX * 12f, body.velocity, "release retains authored velocity");
                int released = count(); host.PreDraw(ref light);
                AssertVfxNear(launch - Terraria.Main.screenPosition, VfxVertexCenter(vertices(released)), "release removes static grip offset");
                AssertVfxNear(VfxVertexCenter(vertices(released)), VfxVertexCenter(vertices(released + 1)), "trail follows release");
                if (pose == "sampled")
                    AssertVfxNear(hand, FrontHandQueuedGrip(batch, released + 2, data.Visual.Grip!), "old held sample retains grip");
                else
                    AssertVfxNear(launch - Terraria.Main.screenPosition, VfxVertexCenter(vertices(released + 2)), "current pose uses released pivot");
                body.position += body.velocity;
                MaterialClock(103); host.AI();
                int flying = count(); host.PreDraw(ref light);
                Vector2 expected = launch + new Vector2(12, 0) - Terraria.Main.screenPosition;
                AssertVfxNear(expected, VfxVertexCenter(vertices(flying)), "flight body stays centered after integration");
                AssertVfxNear(expected, VfxVertexCenter(vertices(flying + 1)), "flight trail follows physical displacement");
            }
        });
    }

    private static void ProjectileArtTileReturnKeepsImpactPivot()
    {
        WithProjectileArt((owner, batch, count, vertices) => {
            foreach (string pose in new[] { "sampled", "current" })
            {
                var data = ProjectileArtData("""
                    {"aim":{"source":"initial","turnOwner":false},
                     "attachment":{"window":{"phase":"returning"},"anchor":"front_hand","axisOffsetPx":17,"normalOffsetPx":5},
                     "returnTrigger":{"onOwnerRelease":false,"onTileCollision":true,"disableTileCollisionOnReturn":true}}
                    """, pose: pose, tileCollide: true);
                var (host, body) = MotionActor(data, owner, Vector2.UnitX * 4f);
                Terraria.Main.dedServ = false;
                MaterialClock(300); host.AI();
                Vector2 impact = body.Center - Terraria.Main.screenPosition;
                Vector2 approach = body.velocity;
                body.velocity = Vector2.Zero; // Native collision clipped the blocked axis after AI.
                Equal(false, host.OnTileCollide(approach), "tile return retains the source");
                Equal(false, body.tileCollide, "return latch has already disabled tile collision");
                Equal(false, host.HasFrontHandAttachment, "visual review keeps the impact pivot until the next AI");
                int hit = count(); Color light = Color.White;
                host.PreDraw(ref light);
                AssertVfxNear(impact, VfxVertexCenter(vertices(hit)), "impact body has not yet moved to the hand");
                AssertVfxNear(impact, VfxVertexCenter(vertices(hit + 1)), "impact trail retains the flight pivot");
                MaterialClock(301); host.AI();
                int returning = count(); host.PreDraw(ref light);
                Equal(true, host.HasFrontHandAttachment, "visual review sees the first returning grip");
                Vector2 hand = owner.RotatedRelativePoint(owner.GetFrontHandPosition(owner.compositeFrontArm.stretch,
                    owner.compositeFrontArm.rotation), addGfxOffY: false);
                AssertVfxNear(hand + new Vector2(17, 5), body.Center, "first return update applies the actual attachment");
                AssertVfxNear(hand - Terraria.Main.screenPosition, FrontHandQueuedGrip(batch, returning, data.Visual.Grip!),
                    "first return update uses the hand grip");
                AssertVfxNear(hand - Terraria.Main.screenPosition, FrontHandQueuedGrip(batch, returning + 1, data.Visual.Grip!),
                    "first return trail uses the hand grip");
                if (pose == "sampled")
                    AssertVfxNear(impact, VfxVertexCenter(vertices(returning + 2)), "sampled impact stays centered after return");
            }
        });
    }

    private static void ProjectileArtIndependentItemTrail()
    {
        WithProjectileArt((owner, batch, count, vertices) => {
            foreach (string mode in new[] { "no_asset", "baked_sprite" })
            foreach (bool withGrip in new[] { false, true })
            {
                var data = ProjectileArtData("""
                    {"aim":{"source":"initial","turnOwner":false},
                     "attachment":{"anchor":"front_hand","axisOffsetPx":17,"normalOffsetPx":5}}
                    """, mode, "item", pose: withGrip ? "current" : "sampled", itemGrip: withGrip);
                Equal(withGrip, data.Visual.Grip is not null, "wire preserves independent root grip presence");
                var (host, body) = MotionActor(data, owner, Vector2.Zero);
                Terraria.Main.dedServ = false;
                MaterialClock(200); host.AI();
                int index = count(); Color light = Color.White;
                host.PreDraw(ref light);
                Equal(index + (mode == "no_asset" ? 1 : 2), count(), "independent item stamp renders with or without a body");
                AssertVfxNear(body.Center - Terraria.Main.screenPosition, VfxVertexCenter(vertices(count() - 1)),
                    "independent item stamp takes the sampled center, never a body grip");
                if (mode == "baked_sprite")
                    AssertVfxNear(body.Center - new Vector2(17, 5) - Terraria.Main.screenPosition,
                        FrontHandQueuedGrip(batch, index, data.RuntimeProgram.TryGetEntity("root")!.Visual.Grip!),
                        "distinct body keeps its own grip");
            }
        });
    }
}
