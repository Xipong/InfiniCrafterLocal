using System;
using System.Collections.Generic;
using System.Text.Json.Nodes;
using InfiniCrafterLocal.Common.Models;
using InfiniCrafterLocal.Common.Runtime;
using InfiniCrafterLocal.Content.Projectiles;
using Microsoft.Xna.Framework;
using MonoMod.RuntimeDetour;
using Terraria;
using Terraria.DataStructures;
using Terraria.ID;

internal static partial class EngineRuntimeChecks
{
    private static void TargetPriorityWireRoundTrip()
    {
        foreach (var (member, legacy) in new[] {
            ("homingModifier", PredictiveMotionFixture(true, 1, null)),
            ("targeting", ChildCombatFixture(targeting: true))
        })
        {
            var document = JsonNode.Parse(legacy.ToNetworkJson())!;
            var component = LaunchRoot(document)[member]!.AsObject();
            Equal(false, component.ContainsKey("targetPolicy"), member + " keeps old priority omission");
            Equal(false, component.ContainsKey("maxLeadTicks"), member + " keeps old direct aim omission");
            foreach (string policy in new[] { "distance_score", "player_assigned_first", "player_assigned_only",
                "boss_first", "lowest_life", "highest_life" })
            {
                component["targetPolicy"] = policy;
                var accepted = GeneratedItemData.FromJson(document.ToJsonString())
                    ?? throw new InvalidOperationException(member + " rejected " + policy);
                var output = LaunchRoot(JsonNode.Parse(accepted.ToNetworkJson())!)[member]!.AsObject();
                Equal(policy, (string?)output["targetPolicy"], member + " retains the exact priority token");
                Equal(false, output.ContainsKey("maxLeadTicks"), member + " priority does not enable prediction");
            }
            foreach (string? invalid in new string?[] { null, "BOSS_FIRST", "boss_first " })
            {
                component["targetPolicy"] = invalid;
                Equal(true, GeneratedItemData.FromJson(document.ToJsonString()) is null,
                    member + " rejects explicit invalid priority " + (invalid ?? "null"));
            }
        }
        var oldSeek = LaunchRoot(JsonNode.Parse(PredictiveMotionFixture(false, 1, null).ToNetworkJson())!)["seek"]![0]!;
        Equal(false, oldSeek.AsObject().ContainsKey("maxLeadTicks"), "old nearest-NPC seek gains no lead option");
    }

    private static void TargetPriorityFiltersAndOrdering()
    {
        TargetPriorityWireRoundTrip();
        using var state = new SentryTargetScope();
        var host = Attach(new Projectile { active = true, owner = 0, Center = new Vector2(1600, 1600) });
        var find = typeof(GeneratedProjectile).GetMethod("FindFiringTarget", SentryPrivate)!
            .CreateDelegate<Func<float, RuntimeTargetingSpec, NPC?>>(host);
        var motion = typeof(GeneratedProjectile).GetMethod("ResolveMotionNpc", SentryPrivate)!
            .CreateDelegate<Func<float, bool, NPC?>>(host);
        var last = typeof(GeneratedProjectile).GetField("_lastTarget", SentryPrivate)!;
        var targeting = new RuntimeTargetingSpec { SameTargetBias = .9f, HardRange = true };
        NPC? Pick() => find(160f, targeting);
        NPC near = state.Target(0, 20f), first = state.Target(1, 120f), second = state.Target(2, -120f);
        state.Owner.MinionAttackTargetNPC = second.whoAmI;
        last.SetValue(host, -1);
        Equal(near, Pick(), "absent policy ranks by distance, ignoring assignment");
        first.boss = second.boss = true;
        targeting.TargetPolicy = "boss_first";
        Equal(first, Pick(), "boss preference precedes score and exact ties keep the lower slot");
        last.SetValue(host, second.whoAmI);
        Equal(second, Pick(), "same rank uses the previous-target discount");
        second.boss = false;
        Equal(first, Pick(), "preferred non-boss cannot outrank eligible boss");
        first.active = false;
        Equal(second, Pick(), "boss policy falls back to ordinary distance score");
        first.active = true;
        first.life = 90; first.lifeMax = 100;
        second.life = 150; second.lifeMax = 10000;
        targeting.TargetPolicy = "lowest_life";
        Equal(first, Pick(), "lowest current life precedes fractional health and bias");
        targeting.TargetPolicy = "highest_life";
        Equal(second, Pick(), "highest current life ignores fractional health");
        second.Center = host.Projectile.Center + Vector2.UnitX * 161f;
        Equal(near, Pick(), "even the highest ranked previous target must satisfy hard range");
        targeting.HardRange = false;
        Equal(second, Pick(), "soft range compares the discounted score");
        last.SetValue(host, -1);
        second.Center = host.Projectile.Center + Vector2.UnitX * 160f;
        Equal(near, Pick(), "soft range excludes the exact score boundary");
        targeting.HardRange = true;
        Equal(second, Pick(), "hard range includes the exact geometric boundary");

        // Bound delegates avoid reflection argument arrays in the measured loop.
        _ = motion(160f, false);
        long before = GC.GetAllocatedBytesForCurrentThread();
        for (int i = 0; i < 128; i++) { _ = Pick(); _ = motion(160f, false); }
        Equal(0L, GC.GetAllocatedBytesForCurrentThread() - before, "target scans allocate nothing per update");

        targeting.RequireLineOfSight = true;
        int checks = 0;
        using var los = new Hook(typeof(Collision).GetMethod(nameof(Collision.CanHit),
            new[] { typeof(Vector2), typeof(int), typeof(int), typeof(Vector2), typeof(int), typeof(int) })!,
            (Func<Vector2, int, int, Vector2, int, int, bool>)((_, _, _, to, _, _) => {
                checks++; return to != second.position;
            }));
        targeting.TargetPolicy = "player_assigned_first";
        Equal(near, Pick(), "blocked assignment falls back to the best visible target");
        Equal(2, checks, "no repeated assignment check or LOS for a losing candidate");
        targeting.TargetPolicy = "player_assigned_only";
        Equal(true, Pick() is null, "blocked assignment cannot redirect an assigned-only shot");
        Equal(3, checks, "assigned-only checks just the assigned NPC");
        targeting.RequireLineOfSight = false;
        second.dontTakeDamage = true;
        Equal(true, Pick() is null, "unchaseable assigned target is refused");
        second.dontTakeDamage = false;
        second.active = false;
        Equal(true, Pick() is null, "inactive assigned target is refused");
        second.active = true;
        second.Center = host.Projectile.Center;
        Equal(true, Pick() is null, "coincident assignment cannot provide an aim direction");
        Equal(second, motion(160f, false), "seek and proximity still see overlapping targets");
        targeting.TargetPolicy = "player_assigned_first";
        Equal(near, Pick(), "coincident assignment does not mask a usable target");
        second.Center = new Vector2(float.NaN, 1600f);
        Equal(near, Pick(), "non-finite assignment does not mask a usable target");
        targeting.TargetPolicy = "player_assigned_only";
        state.Owner.MinionAttackTargetNPC = Terraria.Main.maxNPCs;
        Equal(true, Pick() is null, "invalid target slot never indexes past the NPC array");
        state.Owner.MinionAttackTargetNPC = near.whoAmI;
        state.Owner.active = false;
        Equal(true, Pick() is null, "an inactive owner's stale assignment is ignored");
        state.Owner.active = true;
        host.Projectile.owner = Terraria.Main.maxPlayers;
        Equal(true, Pick() is null, "unowned projectile cannot read another player's target");
    }

    private static void TargetPriorityDrivesHomingAndFiring()
    {
        using var state = new SentryTargetScope();
        var origin = new Vector2(1600f, 1600f);
        var data = SentryTargetingFixture();
        var root = data.RuntimeProgram.TryGetEntity("root")!;
        root.LifetimeTicks = 60;
        root.Targeting.Count = 1; root.Targeting.SpreadRadians = 0d;
        root.Targeting.RequireLineOfSight = false; root.Targeting.SameTargetBias = 0f;
        var sentry = Attach(new Projectile { active = true, owner = 0 });
        var budget = new RuntimeSpawnBudget(12);
        sentry.Configure(data, root, 0, 12, Vector2.UnitX, activationBudget: budget);
        sentry.Projectile.Center = origin;
        var timer = typeof(GeneratedProjectile).GetField("_controllerTimer", SentryPrivate)!;
        var spec = Entity(); spec.Kind = "free_projectile";
        spec.HomingModifier = new() { RangeTiles = 10, MaxTurnRadiansPerUpdate = 3.2f,
            RequireLineOfSight = true, StartDelayTicks = 0, DurationTicks = 20 };
        var homing = Attach(new Projectile { active = true, owner = 0 });
        homing.Configure(new GeneratedItemData(), spec, 0, 8, Vector2.UnitX);
        homing.Projectile.Center = origin;
        ModifierAge(homing, 1);

        state.Target(0, 0f);
        NPC near = state.Target(1, 20f), boss = state.Target(2, 80f), low = state.Target(3, 80f);
        NPC high = state.Target(4, 80f), assigned = state.Target(5, 80f);
        boss.boss = true; boss.Center = origin + new Vector2(80, 80);
        low.life = 40; low.Center = origin + new Vector2(0, 90);
        high.life = high.lifeMax = 300; high.Center = origin + new Vector2(0, -100);
        assigned.Center = origin + new Vector2(-160, 0);
        state.Owner.MinionAttackTargetNPC = assigned.whoAmI;
        bool blocked = false;
        using var sight = new Hook(typeof(Collision).GetMethod(nameof(Collision.CanHitLine),
            new[] { typeof(Vector2), typeof(int), typeof(int), typeof(Vector2), typeof(int), typeof(int) })!,
            (Func<Vector2, int, int, Vector2, int, int, bool>)((_, _, _, to, _, _) =>
                !blocked || to != assigned.position));
        var shots = new List<Vector2>();
        using var native = new Hook(NativeProjectileEntry(),
            (Func<IEntitySource, Vector2, Vector2, int, int, float, int, float, float, float, Projectile>)
            ((source, position, velocity, type, damage, knockback, owner, ai0, ai1, ai2) => {
                shots.Add(velocity); return new Projectile();
            }));
        void Check(string policy, NPC? expected)
        {
            root.Targeting.TargetPolicy = spec.HomingModifier.TargetPolicy = policy;
            Vector2 initial = new Vector2(3.6f, -4.8f);
            homing.Projectile.velocity = initial; homing.Projectile.netUpdate = false;
            InvokeModifier(homing, "ApplyHomingModifier");
            shots.Clear(); timer.SetValue(sentry, 5);
            InvokeModifier(sentry, "ApplyTargetAndFire");
            Equal(12, budget.Remaining, policy + " preserves budget after unregistered native result or refusal");
            Equal(expected is null ? 0 : 1, shots.Count, policy + " native shot count");
            if (expected is null) {
                Equal(initial, homing.Projectile.velocity, policy + " refusal preserves velocity");
                Equal(false, homing.Projectile.netUpdate, policy + " refusal does not sync steering");
                return;
            }
            Vector2 direction = Vector2.Normalize(expected.Center - origin);
            ModifierNear(0f, Vector2.Distance(direction * 6f, homing.Projectile.velocity), policy + " homing");
            ModifierNear(0f, Vector2.Distance(direction * 10f, shots[0]), policy + " shot");
        }
        Check("distance_score", near);
        Check("boss_first", boss);
        Check("lowest_life", low);
        Check("highest_life", high);
        Check("player_assigned_first", assigned);
        Check("player_assigned_only", assigned);
        blocked = true;
        homing.Projectile.velocity = Vector2.UnitY * 6f;
        InvokeModifier(homing, "ApplyHomingModifier");
        Equal(Vector2.UnitY * 6f, homing.Projectile.velocity, "assigned-only homing respects CanHitLine");
        blocked = false;
        assigned.Center = origin + new Vector2(-161, 0);
        Check("player_assigned_first", near);
        Check("player_assigned_only", null);
        state.Owner.MinionAttackTargetNPC = -1;
        Check("player_assigned_only", null);
        Terraria.Main.netMode = NetmodeID.MultiplayerClient; Terraria.Main.myPlayer = 1;
        Check("boss_first", null);
        Terraria.Main.netMode = NetmodeID.Server; Terraria.Main.myPlayer = 255;
        Check("highest_life", null);
    }
}
