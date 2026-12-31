from pathlib import Path
p=Path("BotEval.cpp");s=p.read_text()
def change(a,b):
 global s
 assert s.count(a)==1,a
 s=s.replace(a,b)
change('int g_replaysDone = 0;', '''int g_replaysDone = 0;
	// Only the dedicated offline review jobs use the extra completion receipt.
	// refscan records original states, cfscan evaluates the installed bot.
	bool g_reviewJob = false;
	int g_reviewRestores = 0, g_reviewBad = 0, g_reviewNet = 0;''')
change('''			fclose(f);
		}
	}
	bool g_active''','''			if (closed && g_reviewJob)
				fprintf(f, "BBSCAN1 %d %d %d\\n", g_reviewRestores, g_reviewBad, g_reviewNet);
			fclose(f);
		}
	}
	bool g_active''')
change('''		if (g_snap && g_snap->load_snapshot_index(0))
			++g_rewinds;
		else
			LOG(1, "[BotEval] rewind failed\\n");''','''		if (g_snap && g_snap->load_snapshot_index(0))
		{
			++g_rewinds;
			if (g_reviewJob) ++g_reviewRestores;
		}
		else
		{
			if (g_reviewJob) ++g_reviewBad;
			LOG(1, "[BotEval] rewind failed\\n");
		}''')
change('''	g_plan = plan;
	g_donePath''','''	g_plan = plan;
	g_reviewJob = !plan.jobs.empty() && !plan.jobs[0].windows.empty() &&
		(plan.jobs[0].windows[0].kind == "refscan" || plan.jobs[0].windows[0].kind == "cfscan");
	g_reviewRestores = g_reviewBad = g_reviewNet = 0;
	g_donePath''')
change('''	g_job = jobIndex;
	g_side = side;''','''	g_job = jobIndex;
	g_side = side;
	g_lastRow[0] = 0;
	g_lastRowAct = false;
	if (g_active && g_reviewJob)
	{
		const int v = BotRuntime::GetHealth(0).networkVersion;
		if (v <= 0 || (g_reviewNet && v != g_reviewNet)) ++g_reviewBad;
		g_reviewNet = v;
	}''')
change('''		// The bot ended the round inside a window: back to the recording before anything else runs.''','''		// If the game left the fight on the killing blow, preserve its final HP.
		if (g_reviewJob && g_lastRow[0] && g_lastRowAct && !g_inWindow &&
			g_next < g_plan.jobs[g_job].windows.size() && g_plan.jobs[g_job].windows[g_next].kind == "refscan")
		{
			const int h1 = g_interfaces.player1.GetData()->currentHP;
			const int h2 = g_interfaces.player2.GetData()->currentHP;
			if (h1 <= 0 || h2 <= 0) WriteKoRow(g_side ? h2 : h1, g_side ? h1 : h2);
			g_lastRowAct = false;
		}
		// The bot ended the round inside a window: back to the recording before anything else runs.''')
change('''	bool act = sameRound && frame >= w->start && frame < windowEnd && frame < kFramesPerRound;''','''	const bool readOnlyReview = sameRound && g_reviewJob && w->kind == "refscan";
	bool act = !readOnlyReview && sameRound && frame >= w->start && frame < windowEnd && frame < kFramesPerRound;''')
change('''				++g_saveFailures;''','''				++g_saveFailures;
				if (g_reviewJob) ++g_reviewBad;''')
change('''			g_lastRowAct = act;''','''			g_lastRowAct = act || (readOnlyReview && self->currentHP > 0 && opp->currentHP > 0);''')
p.write_text(s)
