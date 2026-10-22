import {afterEach,describe,it,expect,vi} from 'vitest';
import {act,cleanup,fireEvent,render,screen,waitFor} from '@testing-library/react';
import {useState} from 'react';
import {api} from '../utils/api';
import {CatalogSelect} from './CatalogSelect';
vi.mock('../utils/api',()=>({api:vi.fn()}));
const request=vi.mocked(api);
afterEach(()=>{cleanup();vi.resetAllMocks();});
const page=(items:any[],total=items.length,offset=0)=>({items,total,offset,limit:200});
describe('Form catalogues',()=>{
 it('discards a late response from a previous catalogue',async()=>{
  let old:(value:unknown)=>void=()=>{};
  request.mockImplementation(path=>path.startsWith('/old')?new Promise(resolve=>{old=resolve;}):Promise.resolve(page([{ref:'new',label:'Nouveau'}])));
  const change=vi.fn();
  const view=render(<CatalogSelect path="/old" label="Univers" name="universe" value="" change={change}/>);
  view.rerender(<CatalogSelect path="/new" label="Univers" name="universe" value="" change={change}/>);
  await screen.findByRole('option',{name:'Nouveau'});
  await act(async()=>old(page([{ref:'old',label:'Ancien'}])));
  expect(screen.queryByRole('option',{name:'Ancien'})).toBeNull();
 });
 it('invalidates the selected value on refresh',async()=>{
  request.mockResolvedValue(page([{ref:'world',label:'Test',edition_id:'rules'}]));
  function Form(){const [value,setValue]=useState('');return <CatalogSelect path="/catalog" label="Univers" name="universe" value={value} change={setValue}/>;}
  render(<Form/>);await screen.findByRole('option',{name:'Test'});
  fireEvent.change(screen.getByLabelText('Univers'),{target:{value:'world'}});
  expect(screen.getByLabelText('Univers')).toHaveValue('world');
  request.mockResolvedValue(page([]));fireEvent.click(screen.getByRole('button',{name:'Actualiser les choix'}));
  await waitFor(()=>expect(screen.getByLabelText('Univers')).toHaveValue(''));
  await waitFor(()=>expect(screen.queryByRole('option',{name:'Test'})).toBeNull());
 });
 it('allows pagination past an empty filtered page',async()=>{
  request.mockResolvedValueOnce(page([],201)).mockResolvedValueOnce(page([{ref:'hero',label:'Alix'}],201,200));
  render(<CatalogSelect path="/heroes" label="Personnage" name="character" value="" change={()=>{}}/>);
  const more=await screen.findByRole('button',{name:'Afficher davantage'});
  await waitFor(()=>expect(more).not.toBeDisabled());
  expect(screen.queryByText(/Aucun choix disponible/)).toBeNull();fireEvent.click(more);
  await screen.findByRole('option',{name:'Alix'});
  expect(request.mock.calls[1][0]).toContain('offset=200');
 });
});
